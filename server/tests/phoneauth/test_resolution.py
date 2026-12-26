"""Identifier resolution and enumeration safety (spec §2.1, D1-D6, §9 resolution matrix): every case that must not ring gets
the identical answer through a phantom request, and the ring runs on the background executor only."""
import dataclasses
import statistics
import time

import pytest
from sqlalchemy import update

from e2e_helpers import google_link
from smsgw.db import schema as s

from .conftest import EMAIL, SIM, AllowAll, PhoneWorld


@pytest.fixture
def w(tmp_path):
    w = PhoneWorld(tmp_path)
    w.ns.services.limiter = AllowAll()          # the matrix makes many starts: limits are tested in test_limits.py
    return w


def _google(w, acct, uid):
    """A Google link instead of the password (a Google-only account)."""
    assert w.ns.repos.google_links.add(dataclasses.replace(google_link(uid), account_id=acct.id), limit=5) == "ok"
    _sql(w, s.accounts, s.accounts.c.id == acct.id, password_hash=None)


def _sql(w, table, where, **values):
    with w.ns.engine.begin() as c:
        c.execute(update(table).where(where).values(**values))


def _shape(r):
    return r.status_code, tuple(sorted((k, type(v).__name__) for k, v in r.json.items())), \
        bool(r.headers.get("Set-Cookie")), r.json["expires_in"], r.json["poll_interval_ms"]


def _auth_rings(w):
    w.wait()
    from smsgw.crypto.doorbell import open_doorbell
    out = []
    for _, _, body in w.fcm.calls:
        for ph in w._phones:
            if body["message"]["token"] == ph.token:
                p = open_doorbell(ph.dev.push_key, body["message"]["data"])
                if p["type"] == "auth":
                    out.append((ph, p))
    return out


def _scenario(w, name):
    """Builds one account case; returns the identifier to start with."""
    repos = w.ns.repos
    email = f"{name}@example.com"
    if name == "nonexistent":
        return "nobody@example.com"
    if name == "admin":
        repos.accounts.create("adm2", role="admin", status="active", password_hash="x", email=email)
        return email
    caps = None if name == "nophone" else (() if name == "nocap" else ("phone_auth",))
    _, _, ph = w.user(name, email, caps=caps if caps is not None else ("phone_auth",))
    w._phones.append(ph)
    acct = repos.accounts.by_username(name)
    if name == "nophone":
        _sql(w, s.devices, s.devices.c.account_id == acct.id, status="revoked")
    elif name == "blocked":
        repos.devices.update_status(ph.dev.device_id, "blocked")
    elif name in ("pending", "invited", "disabled"):
        repos.accounts.set_status(acct.id, name)
    elif name == "unclaimed":      # password-less, invited and never claimed: status is not active
        _sql(w, s.accounts, s.accounts.c.id == acct.id, password_hash=None)
        repos.accounts.set_status(acct.id, "invited")
    elif name == "google":
        _google(w, acct, "google-uid-1")
    elif name == "suspended":
        repos.accounts.set_phone_auth_suspended(acct.id, int(w.clock.t) + 3600)
    elif name == "overcap":
        for _ in range(10):
            assert w.browser().start(email).status_code == 200
        w.wait()
        w.fcm.calls.clear()
    return email


CASES = ["ringable", "nophone", "nocap", "blocked", "admin", "pending", "invited", "disabled", "google", "suspended",
         "overcap", "nonexistent", "unclaimed"]
RINGS = {"ringable", "google"}          # D4 (task 70): a Google-linked active user rings like a local one


def test_resolution_matrix_answers_identically_and_rings_only_when_ringable(w):
    w._phones = []
    w.fcm.calls.clear()
    shapes = {}
    for name in CASES:
        ident = _scenario(w, name)
        before = len(_auth_rings(w))
        r = w.browser().start(ident)
        shapes[name] = _shape(r)
        after = _auth_rings(w)
        rang = len(after) - before
        assert rang == (1 if name in RINGS else 0), name
        req = w.ns.repos.login_requests.get(r.json["request_id"])
        assert (req.account_id is not None) == (name in RINGS), name
    assert len(set(shapes.values())) == 1, shapes
    assert all(t.startswith("smsgw-phoneauth") for t in w.fcm.threads), set(w.fcm.threads)   # never in the request


def test_phantom_only_ever_expires(w):
    b = w.browser()
    b.start("nobody@example.com")
    assert b.status().json == {"status": "pending", "expires_in": 120, "resend_in": 30}
    assert b.complete().status_code == 409
    assert b.cancel().json == {"ok": True}
    w.clock.t += 31
    b2 = w.browser()
    b2.start("ghost@example.com")
    w.clock.t += 31
    assert b2.resend().json == {"resend_in": 30}
    w.clock.t += 121
    assert b2.status().json["status"] == "expired"
    assert w.pa.pending_for_device(w.phone.dev and w.ns.repos.devices.get(w.phone.dev.device_id)) == []


def test_identifiers(w):
    w._phones = [w.phone]
    pa = w.pa
    # the account mobile field
    pa.set_account_mobile(w.acct, "0412 345 678")
    for ident in (EMAIL, "ALICE@Example.com ", "+61412345678", "0412345678", SIM, "0400000009", "+61 400 000 009"):
        w.fcm.calls.clear()
        r = w.browser().start(ident)
        assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id == w.acct.id, ident
    # invalid syntax is 422, depending only on the string
    for bad in ("", "   ", "12", "abc", "+999", None, 5, "x@", "@y.z"):
        r = w.app.test_client().post("/api/v1/auth/phone/start", json={"identifier": bad, "client": "web"})
        assert r.status_code == 422 and r.json == {"error": "invalid_identifier"}, bad


def _legacy_sim(w, device_id, number):
    """A SIM row as a version before Task 74b could leave it: another account's number, written past the uniqueness rule."""
    from sqlalchemy import insert as _ins
    from smsgw.db.sql_common import new_id
    with w.ns.engine.begin() as c:
        c.execute(_ins(s.sims).values(id=new_id(), device_id=device_id, subscription_id=7, is_default=False,
                                      login_bidx=w.ns.services.crypto.login_bidx(number)))


def test_same_sim_on_two_accounts_is_refused_and_a_legacy_duplicate_is_a_no_match(w):
    from e2e_helpers import DeviceClient
    shared = [{"subscription_id": 1, "number": "+61400111222", "label": "Main"}]
    _, _, a = w.user("ann", "ann@example.com", sims=shared)
    bc, bh, b = w.user("ben", "ben@example.com", sims=[{"subscription_id": 1, "number": "+61400999888", "label": "B"}])
    # Task 74b: a second account cannot register the number
    p = bc.post("/api/v1/devices/pair", headers=bh).json
    r = DeviceClient(w.app.test_client(), w.clock).register(p["token"], sims=shared)
    assert r.status_code == 409 and r.json["error"] == "number_registered_elsewhere"
    # data from before the rule (two accounts report one number): still zero-or-many = no match
    _legacy_sim(w, b.dev.device_id, "+61400111222")
    r = w.browser().start("0400 111 222")
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is None
    # each still works by email
    r = w.browser().start("ann@example.com")
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is not None


def test_mobile_field_of_a_equal_to_sim_of_b_is_refused_and_a_legacy_duplicate_is_a_no_match(w):
    from smsgw.db.repos import NumberConflict
    _, _, b = w.user("ben", "ben@example.com", sims=[{"subscription_id": 1, "number": "+61400333444", "label": "M"}])
    with pytest.raises(NumberConflict):                                                  # Task 74b
        w.pa.set_account_mobile(w.acct, "+61400333444")
    _sql(w, s.accounts, s.accounts.c.id == w.acct.id, mobile_bidx=w.ns.services.crypto.login_bidx("+61400333444"))
    r = w.browser().start("+61400333444")
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is None


def test_sim_of_a_revoked_device_does_not_identify(w):
    _sql(w, s.devices, s.devices.c.id == w.phone.dev.device_id, status="revoked")
    r = w.browser().start(SIM)
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is None


def test_sim_of_an_offline_device_still_identifies_but_only_active_devices_ring(w):
    w.ns.repos.devices.update_status(w.phone.dev.device_id, "unreachable")
    w.pa.set_account_mobile(w.acct, "+61412345678")
    r = w.browser().start(SIM)
    # identified (exactly one account), but no ringable device: phantom
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is None
    assert w.ns.repos.accounts.ids_by_sim_bidx(w.ns.services.crypto.login_bidx(SIM)) == [w.acct.id]


def test_at_most_five_devices_ring(w):
    for i in range(6):
        w.second_phone(w.user_client, w.user_csrf, f"P{i}")
    r = w.browser().start(EMAIL)
    assert len(w.ns.repos.login_requests.targets(r.json["request_id"])) == 5


@pytest.mark.parametrize("via", ["email", "mobile"])
def test_timing_shape_existing_vs_absent(w, via):
    """§9 timing guard: the median time of start for identifiers that ring and for absent ones is within a ratio of 1.5
    (rings are on the executor; both paths do the same lookups and one insert transaction). A ratio, not an absolute gap,
    so a loaded CI runner does not flake it; the mobile path (SIM index join, decrypt of m) is covered too (review L9).
    Up to three attempts: a real regression fails all of them."""
    real_ids = []
    for i in range(5):
        n = f"t{via[0]}{i}"
        num = f"+6140055{i:04d}"
        w.user(n, f"{n}@example.com", sims=[{"subscription_id": 1, "number": num, "label": "M"}])
        real_ids.append(f"{n}@example.com" if via == "email" else num)

    def absent(i):
        return f"absent{i}@example.com" if via == "email" else f"+6140066{i:04d}"

    def timed(ident):
        c = w.app.test_client()
        t0 = time.perf_counter()
        r = c.post("/api/v1/auth/phone/start", json={"identifier": ident, "client": "web"})
        dt = time.perf_counter() - t0
        assert r.status_code == 200
        return dt

    for _ in range(3):                      # warm-up
        timed(absent(9999))
    ratios = []
    for attempt in range(3):
        real, phantom = [], []
        for i in range(40):
            real.append(timed(real_ids[i % 5]))
            phantom.append(timed(absent(attempt * 100 + i)))
            if i % 10 == 9:
                w.wait()
        w.wait()
        w.clock.t += 3600                   # a fresh hour: the real accounts stay under the ring cap
        ratio = max(statistics.median(real), statistics.median(phantom)) / min(statistics.median(real),
                                                                                statistics.median(phantom))
        ratios.append(round(ratio, 3))
        if ratio < 1.5:
            return
    pytest.fail(f"start timing real vs absent ({via}): median ratios {ratios} >= 1.5")


def test_google_linked_account_rings_and_completes(w):
    """Task 70: a Google-linked active user (no local password) signs in by phone; approval alone is enough."""
    _, _, ph = w.user("gina", "gina@example.com")
    acct = w.ns.repos.accounts.by_username("gina")
    _google(w, acct, "google-uid-9")
    b = w.browser()
    assert b.start("gina@example.com").status_code == 200
    ring = ph.last_auth()
    assert ring["aid"] == acct.id
    assert ph.decide(ring, uv=False).json == {"status": "approved"}
    r = b.complete()
    assert r.status_code == 200, r.json
    assert r.json["account"]["username"] == "gina" and r.json["csrf_token"]
    with b.c.session_transaction() as sess:
        assert sess["account_id"] == acct.id and sess["amr"] == "phone"
