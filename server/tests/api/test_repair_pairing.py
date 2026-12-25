"""Task 45: duplicate-free pairing (hardware_id) and masked `account` in register replies."""
import base64
import hashlib
import json
import threading

import pytest
from flask import Flask

from smsgw.api.admin import make_admin_blueprint
from smsgw.api.v1_device import make_device_blueprint
from smsgw.db.repos import Job

from .test_pairing import Dev, issue, reg_body, server_key, services, user  # noqa: F401

HW = hashlib.sha256(b"smsgw-hw-v1:abc").hexdigest()
HW2 = hashlib.sha256(b"smsgw-hw-v1:other").hexdigest()
REG = "/api/v1/device/register"


@pytest.fixture
def app(services, clock):  # noqa: F811
    from flask import g, jsonify
    from smsgw.deviceauth import require_device
    a = Flask(__name__)
    a.register_blueprint(make_admin_blueprint(services))
    a.register_blueprint(make_device_blueprint(services))

    @a.post("/api/v1/device/ping2")
    @require_device(services.device_auth, clock)
    def ping2():
        return jsonify(device=g.device.id)
    return a


def pair(client, csrf, hw=HW, dev=None, **kw):
    dev = dev or Dev()
    p = issue(client, csrf)
    body = reg_body(dev, p["token"], **kw)
    if hw is not None:
        body["hardware_id"] = hw
    return client.post(REG, json=body), dev


def devices(services):
    return services.repos.devices.list_all()


def test_fresh_register_stores_hardware_id_and_not_repaired(client, services, user):
    r, _ = pair(client, user)
    assert r.status_code == 201
    j = r.get_json()
    assert not j.get("repaired")
    assert services.repos.devices.get(j["device_id"]).hardware_id == HW


def test_second_pairing_updates_in_place(client, services, user):
    r1, d1 = pair(client, user, name="Pixel A", sims=[{"subscription_id": 1, "number": "+61400000001"}])
    j1 = r1.get_json()
    old = services.repos.devices.get(j1["device_id"])
    services.repos.devices.rename(old.id, "My Phone")
    services.repos.devices.update_heartbeat(old.id, 5000, battery=50, network="wifi", app_version="1")
    services.repos.devices.update_status(old.id, "revoked")
    d2 = Dev()
    r2, _ = pair(client, user, dev=d2, name="Renamed", fcm="fcm999-00000000000000000",
                 sims=[{"subscription_id": 7, "number": "+61400000007"}])
    assert r2.status_code == 201, r2.get_data()
    j2 = r2.get_json()
    assert j2["device_id"] == j1["device_id"] and j2["repaired"] is True
    assert j2["device_auth"] != j1["device_auth"] and set(j2) >= {"device_auth", "push_key_b64", "account"}
    assert len(devices(services)) == 1
    n = services.repos.devices.get(j2["device_id"])
    assert n.status == "active" and n.name == "My Phone" and n.created_ts == old.created_ts
    assert n.fcm_token == "fcm999-00000000000000000" and n.device_pubkey == d2.pem()
    assert n.device_auth_hash == hashlib.sha256(j2["device_auth"].encode()).hexdigest()
    assert n.last_heartbeat_ts is None and n.battery is None and n.network is None and n.app_version is None
    assert n.offline_notified is False and n.probe_sent_ts is None
    assert [s.subscription_id for s in services.repos.devices.list_sims(n.id)] == [7]
    assert n.default_sim == 7
    assert services.crypto.decrypt(n.push_key_enc, n.id.encode()) == base64.b64decode(j2["push_key_b64"])
    audits = services.repos.audit.list()
    assert "device.repair" in [e.action for e in audits] and HW not in repr(audits)


def test_default_sim_kept_when_still_present(client, services, user):
    j1 = pair(client, user)[0].get_json()
    services.repos.devices.set_default_sim(j1["device_id"], 5)
    pair(client, user)
    assert services.repos.devices.get(j1["device_id"]).default_sim == 5


def test_old_bearer_no_longer_matches(client, services, user):
    j1 = pair(client, user)[0].get_json()
    h = hashlib.sha256(j1["device_auth"].encode()).hexdigest()
    assert services.repos.devices.by_auth_hash(h)
    pair(client, user)
    assert services.repos.devices.by_auth_hash(h) is None


def test_old_bearer_gets_401_device_unknown(client, services, user, clock):
    d1 = Dev()
    j1 = pair(client, user, dev=d1)[0].get_json()
    pair(client, user)
    ts = str(int(clock.t))
    path = "/api/v1/device/ping2"
    msg = f"POST|{path}|{hashlib.sha256(b'').hexdigest()}|{ts}".encode()
    r = client.post(path, headers={"Authorization": f"Bearer {j1['device_auth']}",
                                   "X-Device-Timestamp": ts, "X-Device-Signature": d1.sign(msg)})
    assert r.status_code == 401 and r.get_json()["error"] == "device_unknown"


def test_jobs_failed_with_device_repaired(client, services, user):
    j1 = pair(client, user)[0].get_json()
    did = j1["device_id"]
    acct = services.repos.devices.get(did).account_id
    for jid, st in (("q1", "queued"), ("l1", "leased"), ("s1", "sent")):
        services.repos.jobs.create(Job(id=jid, account_id=acct, device_id=did, to_enc=b"x", to_blind="b",
                                       text_enc=b"y", state=st, created_ts=1, updated_ts=1))
    pair(client, user)
    jr = services.repos.jobs
    assert jr.get("q1").state == "failed" and jr.get("q1").failure_reason == "device_repaired"
    assert jr.get("l1").state in ("failed", "unknown") and jr.get("l1").failure_reason == "device_repaired"
    assert jr.get("s1").state == "sent"


def test_blocked_device_stays_blocked(client, services, user):
    j1 = pair(client, user)[0].get_json()
    services.repos.devices.update_status(j1["device_id"], "blocked")
    before = services.repos.devices.get(j1["device_id"])
    r, _ = pair(client, user, fcm="fcmNEW-00000000000000000")
    assert r.status_code == 403 and r.get_json()["error"] == "device_blocked"
    assert services.repos.devices.get(j1["device_id"]) == before and len(devices(services)) == 1


@pytest.mark.parametrize("st", ["unreachable", "unregistered", "revoked"])
def test_reactivates_from_status(client, services, user, st):
    j1 = pair(client, user)[0].get_json()
    services.repos.devices.update_status(j1["device_id"], st)
    r, _ = pair(client, user)
    assert r.status_code == 201 and services.repos.devices.get(j1["device_id"]).status == "active"


def test_other_account_same_hardware_id_is_refused(client, services, user, app):
    """Task 74b (user design): the same phone (hardware_id) on ANOTHER account is refused until its holder removes it; nothing is
    written and the code stays unspent. Revoked (removed) devices do not hold the phone."""
    from smsgw.identity import hash_password
    from .test_admin_api import PW, login
    first, _ = pair(client, user)
    services.repos.accounts.create("second", status="active", now=1, password_hash=hash_password(PW, 1000))
    c2 = app.test_client()
    tok2 = login(c2, "second")
    r, _ = pair(c2, tok2, sims=[{"subscription_id": 1, "number": "+61499111222", "label": "B"}])
    assert r.status_code == 409 and r.get_json()["error"] == "number_registered_elsewhere"
    assert len(devices(services)) == 1
    services.repos.devices.update_status(first.get_json()["device_id"], "revoked")
    r, _ = pair(c2, tok2, sims=[{"subscription_id": 1, "number": "+61499111222", "label": "B"}])
    assert r.status_code == 201 and not r.get_json().get("repaired")
    assert len(devices(services)) == 2


def test_different_hardware_id_separate_and_missing_is_legacy(client, services, user):
    pair(client, user)
    pair(client, user, hw=HW2)
    r, _ = pair(client, user, hw=None)
    r2, _ = pair(client, user, hw=None)
    assert r.status_code == r2.status_code == 201 and r.get_json()["device_id"] != r2.get_json()["device_id"]
    assert len(devices(services)) == 4
    assert not r.get_json().get("repaired")


@pytest.mark.parametrize("bad", ["", "ABC", "A" * 64, HW.upper(), HW[:-1], HW + "0", "g" * 64, 5, ["x"], True])
def test_invalid_hardware_id_is_422(client, services, user, bad):
    p = issue(client, user)
    body = reg_body(Dev(), p["token"])
    body["hardware_id"] = bad
    r = client.post(REG, json=body)
    assert r.status_code == 422, r.get_data()
    assert services.repos.pairing.by_hash(hashlib.sha256(p["token"].encode()).hexdigest()).used is False


def test_hardware_id_never_logged(client, services, user, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    pair(client, user)
    pair(client, user)
    assert HW not in caplog.text


def test_old_row_without_hardware_id_is_not_merged(client, services, user):
    j = pair(client, user, hw=None)[0].get_json()
    pair(client, user)
    assert len(devices(services)) == 2 and services.repos.devices.get(j["device_id"]).hardware_id is None


def test_code_consumed_once_on_repair(client, services, user):
    pair(client, user)
    p = issue(client, user)
    body = reg_body(Dev(), p["token"])
    body["hardware_id"] = HW
    assert client.post(REG, json=body).status_code == 201
    assert client.post(REG, json=body).status_code == 410


def test_concurrent_registers_same_hardware_id_one_row(client, services, user, app):
    codes = [issue(client, user) for _ in range(4)]
    out, errs = [], []
    bar = threading.Barrier(len(codes))

    def go(p):
        try:
            c = app.test_client()
            body = reg_body(Dev(), p["token"])
            body["hardware_id"] = HW
            bar.wait()
            out.append(c.post(REG, json=body))
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=go, args=(p,)) for p in codes]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs, errs
    assert sorted(r.status_code for r in out) == [201] * len(codes), [r.get_data() for r in out]
    assert len(devices(services)) == 1
    assert sum(1 for r in out if r.get_json().get("repaired")) == len(codes) - 1


# ---- account display ----
@pytest.mark.parametrize("email,username,want", [
    ("philg@aspedia.net", "member", "ph…@aspedia.net"),
    ("ab@x.org", "member", "a…@x.org"),
    ("abc@x.org", "member", "a…@x.org"),
    ("abcd@x.org", "member", "ab…@x.org"),
    (None, "member", "me…"),
    (None, "abc", "a…"),
    (None, "ab", "a…"),
    (None, "a", "a…"),
    (None, "abcd", "ab…"),
])
def test_account_display_mask(email, username, want):
    from smsgw.accountdisplay import account_display
    from smsgw.db.repos import Account
    assert account_display(Account(id="IDIDID", username=username, email=email)) == want


def test_register_reply_account(client, services, user):
    j = pair(client, user)[0].get_json()
    assert j["account"] == {"display": "me…"}


def test_register_reply_account_uses_email(client, services, user):
    acct = [a for a in services.repos.accounts.list_all() if a.username == "member"][0]
    services.repos.accounts.set_email(acct.id, "member@example.com", verified=True)
    j = pair(client, user)[0].get_json()
    assert j["account"] == {"display": "me…@example.com"}
