"""Task 74b (the user's design for final-review-phoneauth.md H2/M1): a phone number, and a phone, are registered on ONE account.

The user's scenario: Person A registers device A; Person B tries to register the same number (or device A) on their account:
refused (409 number_registered_elsewhere, "contact the administrator"), an admin audit entry for investigation, and a notice to
device A that someone tried. Once A removes device A, B can add it. Covers pairing, the same-account re-pair, the heartbeat SIM
list (withheld), the account mobile field, a concurrent race, the notice rate limit, the web alert and the absence of PII."""
import logging
import re
import threading

import pytest

from e2e_helpers import DeviceClient
from smsgw.crypto.doorbell import open_doorbell
from smsgw.numberconflict import NOTICE_WINDOW_S

from .conftest import SIM, PhoneWorld

MSG = "This phone number is already registered on another account. Contact the server administrator."
DETAIL = re.compile(r"^holding_account=[0-9a-f]{32} source=(pairing|heartbeat|mobile) via=(sim|mobile|hardware) "
                    r"notice=(queued|none|rate_limited)$")


@pytest.fixture
def w(tmp_path):
    return PhoneWorld(tmp_path)


def _sims(number, sid=1):
    return [{"subscription_id": sid, "number": number, "label": "Main"}]


def _code(client, csrf):
    r = client.post("/api/v1/devices/pair", headers=csrf)
    assert r.status_code == 200, r.json
    return r.json


def _register(w, code, number=SIM, **kw):
    dev = DeviceClient(w.app.test_client(), w.clock)
    return dev, dev.register(code["token"], sims=_sims(number), **kw)


def _notices(w, phone):
    assert w.ns.conflicts.wait_idle(10)
    return phone.bells("notice")


def _conflicts(w):
    return w.audit("device.number_conflict")


def _admin_audit(w):
    r = w.admin.get("/api/v1/admin/audit?action=device.number_conflict", headers=w.acsrf)
    assert r.status_code == 200
    return r.json["entries"]


def test_the_users_scenario_end_to_end(w):
    a_phone = w.phone                                       # Person A (alice) registered device A, which reports SIM
    bc, bh, b_phone = w.user("bob", "bob@example.com")     # Person B has an account (and a phone of their own)
    code = _code(bc, bh)
    _, r = _register(w, code)                               # B tries to register A's number on B's account
    assert r.status_code == 409 and r.json == {"error": "number_registered_elsewhere", "message": MSG}
    # nothing written; the code is still unspent (the safer choice: nothing changed, it still expires in 15 min)
    assert [d.id for d in w.ns.repos.devices.list_for_account(w.ns.repos.accounts.by_username("bob").id)] == [b_phone.dev.device_id]
    assert bc.get(f"/api/v1/pairing/{code['pairing_id']}").json["status"] == "pending"
    # the admin can investigate: actor = B, target = A's device, ids only
    bob = w.ns.repos.accounts.by_username("bob")
    [e] = _admin_audit(w)
    assert (e["actor_id"], e["target_type"], e["target_id"]) == (bob.id, "device", a_phone.dev.device_id)
    assert DETAIL.match(e["detail"]) and f"holding_account={w.acct.id}" in e["detail"] and "source=pairing" in e["detail"]
    # device A got the notice (fresh push id, kind number_conflict, nothing about B); B's phone got nothing
    [n] = _notices(w, a_phone)
    assert n["type"] == "notice" and n["kind"] == "number_conflict" and n["ts"] == int(w.clock.t)
    assert re.fullmatch(r"notice-[0-9a-f]{32}", n["push_id"])
    assert set(n) == {"v", "type", "server_url", "push_id", "challenge_key", "kind", "ts"}
    assert b_phone.bells("notice") == []
    # A's Devices page shows the alert
    devs = w.user_client.get("/api/v1/devices").json["devices"]
    assert devs[0]["alerts"] == [{"kind": "number_conflict", "ts": int(w.clock.t)}]
    # A removes device A; then B can add it, with the SAME code
    r = w.user_client.delete(f"/api/v1/devices/{a_phone.dev.device_id}", json={"confirm": "remove"}, headers=w.user_csrf)
    assert r.status_code == 200
    _, r = _register(w, code)
    assert r.status_code == 201, r.json
    assert w.ns.repos.accounts.ids_by_sim_bidx(w.ns.services.crypto.login_bidx(SIM)) == [bob.id]


def test_the_same_phone_by_hardware_id_is_refused_on_another_account(w):
    hw = "ab" * 32
    code = _code(w.user_client, w.user_csrf)
    dev = DeviceClient(w.app.test_client(), w.clock)
    r = _register_hw(w, dev, code, hw, "+61400222333")
    assert r.status_code == 201, r.json
    bc, bh, _ = w.user("bob", "bob@example.com")
    r = _register_hw(w, DeviceClient(w.app.test_client(), w.clock), _code(bc, bh), hw, "+61400444555")
    assert r.status_code == 409 and r.json["error"] == "number_registered_elsewhere"
    [e] = _conflicts(w)
    assert "via=hardware" in e.detail and e.target_id == dev.device_id


def _register_hw(w, dev, code, hw, number):
    fcm = "fcm-hw".ljust(20, "0")
    proof = code["token"]
    body = {"token": proof, "fcm_token": fcm, "name": "P", "device_pubkey": dev.key.pem(),
            "signature": dev.key.sign(f"{fcm}|{proof}".encode()), "sims": _sims(number), "hardware_id": hw}
    r = dev.c.post("/api/v1/device/register", json=body)
    if r.status_code == 201:
        dev.auth, dev.device_id = r.json["device_auth"], r.json["device_id"]
    return r


def test_same_account_repair_is_in_place_and_a_second_phone_may_share_the_number(w):
    hw = "cd" * 32
    first = DeviceClient(w.app.test_client(), w.clock)
    assert _register_hw(w, first, _code(w.user_client, w.user_csrf), hw, SIM).status_code == 201
    again = DeviceClient(w.app.test_client(), w.clock)
    r = _register_hw(w, again, _code(w.user_client, w.user_csrf), hw, SIM)
    assert r.status_code == 201 and r.json.get("repaired") is True and r.json["device_id"] == first.device_id
    _, r = _register(w, _code(w.user_client, w.user_csrf))      # a third phone of the SAME account with the same number
    assert r.status_code == 201
    assert _conflicts(w) == []


def test_a_phone_unpaired_by_itself_frees_the_number(w):
    w.ns.repos.devices.update_status(w.phone.dev.device_id, "revoked")
    bc, bh, _ = w.user("bob", "bob@example.com")
    _, r = _register(w, _code(bc, bh))
    assert r.status_code == 201


def test_heartbeat_withholds_a_conflicting_number_and_keeps_working(w):
    bc, bh, b_phone = w.user("bob", "bob@example.com")
    bob = w.ns.repos.accounts.by_username("bob")
    sims = [{"subscription_id": 1, "number": SIM, "label": "A's"}, {"subscription_id": 2, "number": "+61400666777", "label": "own"}]
    r = b_phone.heartbeat(sims=sims)
    assert r.json["sims_withheld"] == [1] and "server_time" in r.json
    rows = {x.subscription_id: x for x in w.ns.repos.devices.list_sims(b_phone.dev.device_id)}
    assert rows[1].number_enc is None and rows[1].login_bidx is None and rows[1].label == "A's"
    assert rows[2].login_bidx == w.ns.services.crypto.login_bidx("+61400666777")
    view = next(d for d in bc.get("/api/v1/devices").json["devices"] if d["id"] == b_phone.dev.device_id)
    assert [s["number"] for s in view["sims"]] == [None, "+61400666777"]
    assert w.ns.repos.accounts.ids_by_sim_bidx(w.ns.services.crypto.login_bidx(SIM)) == [w.acct.id]
    [e] = _conflicts(w)
    assert e.actor_id == bob.id and "source=heartbeat" in e.detail
    assert len(_notices(w, w.phone)) == 1
    # every later heartbeat repeats the list: still withheld, no new audit entry, no second notice (24 h slot)
    for _ in range(3):
        w.clock.t += 900
        assert b_phone.heartbeat(sims=sims).json["sims_withheld"] == [1]
    assert len(_conflicts(w)) == 1 and len(_notices(w, w.phone)) == 1
    # A's own heartbeat is unaffected
    assert "sims_withheld" not in w.phone.heartbeat(sims=_sims(SIM)).json


def test_mobile_field_conflicts_both_ways_and_same_account_is_fine(w):
    bc, bh, b_phone = w.user("bob", "bob@example.com")
    from e2e_helpers import USER_PW
    r = bc.put("/api/v1/account/mobile", json={"mobile": "0400 000 009", "password": USER_PW}, headers=bh)
    assert r.status_code == 409 and r.json == {"error": "number_registered_elsewhere", "message": MSG}
    assert w.ns.repos.accounts.by_username("bob").mobile_bidx is None
    [e] = _conflicts(w)
    assert "source=mobile" in e.detail and "via=sim" in e.detail
    # A may set A's own SIM number as A's mobile
    r = w.user_client.put("/api/v1/account/mobile", json={"mobile": SIM, "password": USER_PW}, headers=w.user_csrf)
    assert r.status_code == 200
    # a number held as A's mobile field refuses B's phone, and the notice goes to all of A's active phones
    r = w.user_client.put("/api/v1/account/mobile", json={"mobile": "+61412345678", "password": USER_PW}, headers=w.user_csrf)
    assert r.status_code == 200
    w.clock.t += NOTICE_WINDOW_S + 1
    _, r = _register(w, _code(bc, bh), "0412 345 678")
    assert r.status_code == 409
    e = _conflicts(w)[0]
    assert (e.target_type, e.target_id) == ("account", w.acct.id) and "via=mobile" in e.detail
    assert len(_notices(w, w.phone)) == 2


def test_notice_rate_limit_per_holder_and_attempter(w):
    bc, bh, _ = w.user("bob", "bob@example.com")
    cc, ch, _ = w.user("carol", "carol@example.com")
    for _ in range(3):
        _, r = _register(w, _code(bc, bh))
        assert r.status_code == 409
    assert len(_notices(w, w.phone)) == 1
    assert sorted(e.detail.rsplit(" ", 1)[1] for e in _conflicts(w)) == ["notice=queued", "notice=rate_limited",
                                                                         "notice=rate_limited"]      # every attempt is audited
    _, r = _register(w, _code(cc, ch))                             # another attempting account: its own slot
    assert r.status_code == 409 and len(_notices(w, w.phone)) == 2
    w.clock.t += NOTICE_WINDOW_S + 1                               # a day later bob may trigger one again
    _, r = _register(w, _code(bc, bh))
    assert len(_notices(w, w.phone)) == 3


def test_web_alert_is_dismissible_and_owner_only(w):
    bc, bh, b_phone = w.user("bob", "bob@example.com")
    _register(w, _code(bc, bh))
    d = w.phone.dev.device_id
    assert bc.delete(f"/api/v1/devices/{d}/alerts/number_conflict", headers=bh).status_code == 404     # not bob's
    assert w.user_client.delete(f"/api/v1/devices/{d}/alerts/other", headers=w.user_csrf).status_code == 404
    assert w.user_client.delete(f"/api/v1/devices/{d}/alerts/number_conflict").status_code == 403       # CSRF
    r = w.user_client.delete(f"/api/v1/devices/{d}/alerts/number_conflict", headers=w.user_csrf)
    assert r.status_code == 200 and r.json == {"ok": True, "cleared": True}
    assert w.user_client.get("/api/v1/devices").json["devices"][0]["alerts"] == []
    r = w.user_client.delete(f"/api/v1/devices/{d}/alerts/number_conflict", headers=w.user_csrf)
    assert r.json == {"ok": True, "cleared": False}


def test_two_concurrent_registrations_of_one_number_end_with_one_account(w):
    """Race: two accounts register the same fresh number at the same moment, several rounds. Exactly one wins each round."""
    from .conftest import AllowAll
    w.ns.services.limiter = AllowAll()          # 12 registrations from one test IP inside a minute
    bc, bh, _ = w.user("bob", "bob@example.com")
    cc, ch, _ = w.user("carol", "carol@example.com")
    for i in range(6):
        number = f"+6140055{i:04d}"
        codes = [_code(bc, bh), _code(cc, ch)]
        devs = [DeviceClient(w.app.test_client(), w.clock) for _ in codes]
        barrier, out = threading.Barrier(2), [None, None]

        def go(k):
            barrier.wait()
            out[k] = devs[k].register(codes[k]["token"], sims=_sims(number), fcm_token=f"fcm-race-{i}-{k}").status_code
        ts = [threading.Thread(target=go, args=(k,)) for k in (0, 1)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        assert sorted(out) == [201, 409], (i, out)
        assert len(w.ns.repos.accounts.ids_by_sim_bidx(w.ns.services.crypto.login_bidx(number))) == 1


def test_no_number_or_name_in_logs_or_audit(w, caplog):
    caplog.set_level(logging.DEBUG)
    bc, bh, b_phone = w.user("bob", "bob@example.com")
    _register(w, _code(bc, bh))
    b_phone.heartbeat(sims=_sims(SIM))
    from e2e_helpers import USER_PW
    bc.put("/api/v1/account/mobile", json={"mobile": SIM, "password": USER_PW}, headers=bh)
    w.ns.conflicts.wait_idle(10)
    text = "\n".join(r.getMessage() for r in caplog.records)
    bob = w.ns.repos.accounts.by_username("bob")
    assert f"number conflict: attempting_account={bob.id[:8]} holding_account={w.acct.id[:8]}" in text
    for secret in (SIM, SIM[3:], "400000009", "alice", "bob@", "alice-phone", "bob-phone"):
        assert secret not in text, secret
    for e in _conflicts(w):
        assert DETAIL.match(e.detail), e.detail
    warn = [r for r in caplog.records if "number conflict" in r.getMessage() and r.levelno == logging.WARNING]
    assert warn and all(re.fullmatch(r"number conflict: attempting_account=[0-9a-f]{8} holding_account=[0-9a-f]{8} "
                                     r"source=\w+ via=\w+", r.getMessage()) for r in warn)


def test_the_notice_payload_matches_the_shared_vector_rules(w):
    """The ring the server sends opens with the device's push key under the documented rules (docs/test-vectors-notice.json)."""
    bc, bh, _ = w.user("bob", "bob@example.com")
    _register(w, _code(bc, bh))
    assert w.ns.conflicts.wait_idle(10)
    sent = [body["message"]["data"] for _, _, body in w.fcm.calls if body["message"]["token"] == w.phone.token]
    opened = [open_doorbell(w.phone.dev.push_key, d) for d in sent]
    assert [o["type"] for o in opened if o["type"] == "notice"] == ["notice"]


def test_a_holder_without_an_active_phone_still_holds_the_number_and_gets_no_ring(w):
    w.ns.repos.devices.update_status(w.phone.dev.device_id, "unreachable")       # not revoked: still holds it
    bc, bh, _ = w.user("bob", "bob@example.com")
    _, r = _register(w, _code(bc, bh))
    assert r.status_code == 409
    [e] = _conflicts(w)
    assert e.detail.endswith("notice=none")
    assert _notices(w, w.phone) == []
    assert w.ns.repos.devices.get(w.phone.dev.device_id).number_alert_ts is not None        # the web alert still shows
