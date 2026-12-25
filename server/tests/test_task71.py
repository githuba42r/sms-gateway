"""Task 71: the outstanding final-review server findings (L1-L9, nits, deferred ledger items) at app level."""
import json

import pytest

from e2e_helpers import SA, make_app, pair_device, user_session
from jobs.conftest import Clock
import io

from e2e_helpers import make_settings
from smsgw import cli
from smsgw.fcm import GOOGLE_TOKEN_URIS, ServiceAccountError, check_endpoints, validate_service_account
from smsgw.live import LiveHub, TooManyStreams
from smsgw.ratelimit import InProcessRateLimiter

PW = "correct horse battery"


@pytest.fixture
def world(tmp_path):
    clock = Clock()
    app, fcm, _ = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)
    return app, clock, fcm, c, csrf


# ---- L2: login CSRF ----
def test_form_encoded_login_never_sets_a_session(world):
    app, *_ = world
    c = app.test_client()
    for kw in ({"data": {"username": "alice", "password": PW}},
               {"data": json.dumps({"username": "alice", "password": PW}), "content_type": "text/plain"}):
        r = c.post("/api/v1/auth/login", headers={"Origin": "https://evil.example"}, **kw)
        assert r.status_code == 401 and "session=" not in r.headers.get("Set-Cookie", "")
    assert c.get("/api/v1/auth/csrf").status_code == 401
    r = c.post("/api/v1/auth/login", json={"username": "alice", "password": PW})
    assert r.status_code == 200 and "session=" in r.headers["Set-Cookie"]


def test_form_encoded_setup_and_signup_read_as_empty(tmp_path):
    app, *_ = make_app(tmp_path, Clock())
    c = app.test_client()
    assert c.post("/setup", data={"username": "boss", "password": PW}).status_code == 400
    assert not app.extensions["smsgw"].services.accounts.has_admin()


# ---- L1: device signature replay ----
def test_a_replayed_device_request_is_refused(world):
    app, clock, _, c, csrf = world
    dev = pair_device(c, csrf, clock)
    path = "/api/v1/device/heartbeat"
    body = json.dumps({"battery": 50}).encode()
    h = dev.headers("POST", path, body)
    assert dev.c.post(path, data=body, headers=h).status_code == 200
    r = dev.c.post(path, data=body, headers=h)                       # the captured request, sent again
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}
    assert dev.post(path, {"battery": 50}).status_code == 200       # a fresh signature (same second) works
    clock.t += 301                                                  # outside the window the timestamp is refused anyway
    assert dev.c.post(path, data=body, headers=h).status_code == 401


# ---- L3: sessions and password ----
def _login(app, username="alice", password=PW):
    c = app.test_client()
    r = c.post("/api/v1/auth/login", json={"username": username, "password": password})
    return c, r


def test_sign_out_other_sessions(world):
    app, _, _, a, csrf = world
    b, r = _login(app)
    assert b.get("/api/v1/auth/csrf").status_code == 200
    r = a.post("/api/v1/account/sessions/revoke", headers=csrf, json={})
    assert r.status_code == 200 and r.json == {"ok": True}
    assert b.get("/api/v1/auth/csrf").status_code == 401           # the other browser is out at once
    assert b.get("/api/v1/devices").status_code == 401
    assert a.get("/api/v1/devices").status_code == 200              # this one stays, same CSRF token
    assert a.post("/api/v1/account/sessions/revoke", headers=csrf, json={}).status_code == 200
    c, r = _login(app)
    assert r.status_code == 200 and c.get("/api/v1/devices").status_code == 200   # signing in again works
    actions = [e["action"] for e in app.extensions["smsgw"].services.audit.list(limit=20)]
    assert "account.sessions.revoke" in actions


def test_sessions_issued_before_the_epoch_existed_stay_valid(world):
    app, _, _, a, _ = world
    with a.session_transaction() as s:
        s.pop("epoch")                                              # a cookie from before migration 0017
    assert a.get("/api/v1/devices").status_code == 200


def test_change_password(world):
    app, _, _, a, csrf = world
    b, _ = _login(app)
    post = lambda body: a.post("/api/v1/account/password", headers=csrf, json=body)
    assert post({"current_password": "wrong password", "new_password": "a new password"}).status_code == 403
    r = post({"current_password": PW, "new_password": "short"})
    assert r.status_code == 422 and r.json["error"] == "invalid_password"
    assert post({"current_password": PW, "new_password": "a new password"}).json == {"ok": True}
    assert b.get("/api/v1/devices").status_code == 401              # other sessions signed out
    assert a.get("/api/v1/devices").status_code == 200              # this one stays
    assert _login(app)[1].status_code == 401
    assert _login(app, password="a new password")[1].status_code == 200
    # CSRF is enforced like on every session write
    assert a.post("/api/v1/account/password", json={"current_password": "a new password",
                                                    "new_password": "x" * 12}).status_code == 403


def test_change_password_needs_the_code_when_two_factor_is_on(world):
    from smsgw import totp
    app, clock, _, a, csrf = world
    secret = a.post("/api/v1/account/totp/begin", headers=csrf).json["secret"]
    b, _ = _login(app)                                              # signed in before 2FA was turned on
    code = totp.code_at(secret, clock.t)
    assert a.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": code}).status_code == 200
    assert b.get("/api/v1/devices").status_code == 401              # turning 2FA on ended the other session
    assert a.get("/api/v1/devices").status_code == 200
    r = a.post("/api/v1/account/password", headers=csrf, json={"current_password": PW, "new_password": "another pw 1"})
    assert r.status_code == 403
    clock.t += 30
    code = totp.code_at(secret, clock.t)
    r = a.post("/api/v1/account/password", headers=csrf,
               json={"current_password": PW, "new_password": "another pw 1", "code": code})
    assert r.status_code == 200


def test_cli_reset_password_signs_out_every_browser(world, tmp_path):
    app, *_, a, _ = world
    assert a.get("/api/v1/devices").status_code == 200
    s = make_settings(tmp_path)
    env = {"PUBLIC_URL": s.public_url, "MASTER_KEY_FILE": str(s.master_key_file),
           "SERVER_KEY_FILE": str(s.server_key_file), "DATABASE_URL": s.database_url}
    out, err = io.StringIO(), io.StringIO()
    code = cli.run(["admin", "reset-password", "alice", "--stdin"], env, stdin=io.StringIO("brand new passphrase\n"),
                   stdout=out, stderr=err, getpass=lambda prompt="": "")
    assert code == 0, err.getvalue()
    assert a.get("/api/v1/devices").status_code == 401


# ---- L4: FCM service account endpoints ----
def test_service_account_token_uri_is_pinned_to_google():
    assert check_endpoints(dict(SA))["token_uri"] == GOOGLE_TOKEN_URIS[0]
    for uri in GOOGLE_TOKEN_URIS:
        assert check_endpoints({**SA, "token_uri": uri})["token_uri"] == uri
    for bad in ("http://169.254.169.254/token", "https://oauth2.googleapis.com.evil.example/token",
                "https://127.0.0.1:8080/token"):
        with pytest.raises(ValueError):
            check_endpoints({**SA, "token_uri": bad})
    for bad in ("proj/../../x", "proj?x=1", "Proj", "a b", ""):
        with pytest.raises(ValueError):
            check_endpoints({**SA, "project_id": bad})
    assert check_endpoints({**SA, "project_id": "example.com:my-project"})
    with pytest.raises(ServiceAccountError, match="token_uri"):
        validate_service_account({**SA, "token_uri": "http://10.0.0.1/"}, lambda info: (lambda: "t"))


def test_a_stored_key_with_a_foreign_token_uri_is_unusable(world):
    app, *_ = world
    ns = app.extensions["smsgw"]
    fcm = ns.fcm
    import base64
    from smsgw.fcm import SETTING_KEY
    blob = ns.services.crypto.encrypt(json.dumps({**SA, "token_uri": "http://10.0.0.1/"}).encode(), SETTING_KEY.encode())
    ns.repos.settings.set(SETTING_KEY, base64.b64encode(blob).decode())
    assert fcm.get() is None and "token_uri" in fcm.last_error


# ---- L6 / L7: rate limiter ----
def test_ipv6_churn_cannot_evict_other_buckets():
    lim = InProcessRateLimiter(clock=lambda: 1000.0, max_keys=200, keys_per_v6_group=16)
    assert lim.allow("login:ip:198.51.100.7", 2, 60) and lim.allow("login:ip:198.51.100.7", 2, 60)
    for i in range(5000):                                           # one /48, thousands of /64s
        lim.allow(f"login:ip:2001:db8:1:{i:x}::/64", 20, 60)
    assert not lim.allow("login:ip:198.51.100.7", 2, 60)            # the victim's window survived
    assert len(lim._hits) <= 16 + 2
    assert not all(lim.allow(f"login:ip:2001:db8:1:{i:x}::/64", 20, 60) for i in range(100, 130))   # shared overflow


def test_cost_is_all_or_nothing():
    lim = InProcessRateLimiter(clock=lambda: 1000.0)
    assert lim.allow("k", 10, 60, cost=7)
    assert not lim.allow("k", 10, 60, cost=4)                       # would exceed: nothing taken
    assert lim.allow("k", 10, 60, cost=3)
    assert not lim.allow("k", 10, 60)


def test_send_rate_counts_recipients(tmp_path):
    clock = Clock()
    app, *_ = make_app(tmp_path, clock, settings={"send_rate_per_min": 30})
    c = app.test_client()
    csrf = user_session(c)
    pair_device(c, csrf, clock)
    nums = [f"+6141234{i:04d}" for i in range(20)]
    assert c.post("/api/v1/messages", headers=csrf, json={"to": nums, "text": "hi"}).status_code == 202
    r = c.post("/api/v1/messages", headers=csrf, json={"to": nums, "text": "hi"})
    assert r.status_code == 429 and r.headers["Retry-After"]
    ns = app.extensions["smsgw"]
    assert len([j for j in ns.repos.jobs.list_queued_for_device(ns.repos.devices.list_for_account(
        ns.repos.accounts.by_username("alice").id)[0].id)]) == 20   # nothing of the refused request was queued
    for i in range(10):
        assert c.post("/api/v1/messages", headers=csrf, json={"to": nums[i], "text": "hi"}).status_code == 202
    assert c.post("/api/v1/messages", headers=csrf, json={"to": nums[0], "text": "hi"}).status_code == 429


def test_decrypt_heavy_reads_are_rate_limited(world):
    app, *_ , c, _ = world
    ns = app.extensions["smsgw"]
    seen = []
    real = ns.services.limiter.allow

    def spy(key, limit, window_s, **kw):
        seen.append((key.split(":")[0], limit, window_s))
        return real(key, limit, window_s, **kw)
    ns.services.limiter.allow = spy
    assert c.get("/api/v1/messages").status_code == 200
    assert c.get("/api/v1/conversations").status_code == 200
    assert c.get("/api/v1/contacts").status_code == 200
    assert {("msglist", 600, 60), ("convlist", 600, 60), ("contactlist", 600, 60)} <= set(seen)
    ns.services.limiter.allow = lambda *a, **kw: False
    r = c.get("/api/v1/conversations")
    assert r.status_code == 429 and r.headers["Retry-After"]


# ---- L9: live streams ----
def test_live_streams_per_ip_and_reserved_slots():
    hub = LiveHub(max_streams=16, per_account=6, per_ip=8, reserved=4)
    for i in range(8):
        hub.subscribe(f"acct{i // 4}", ip="10.0.0.1")
    with pytest.raises(TooManyStreams) as e:
        hub.subscribe("acct9", ip="10.0.0.1")
    assert e.value.scope == "ip"
    for i in range(4):
        hub.subscribe("acct2", ip=f"10.0.1.{i}")                    # 12 open: the last 4 are reserved
    with pytest.raises(TooManyStreams) as e:
        hub.subscribe("acct2", ip="10.0.2.1")                       # an account that already has a stream
    assert e.value.scope == "server"
    for i in range(4):
        hub.subscribe(f"new{i}", ip=f"10.0.3.{i}")                  # accounts without a stream still get in
    with pytest.raises(TooManyStreams):
        hub.subscribe("new9", ip="10.0.4.1")                        # full
    assert hub.stream_count() == 16


def test_unsubscribe_frees_the_ip_slot():
    hub = LiveHub(max_streams=16, per_account=6, per_ip=1, reserved=0)
    sub, _, _ = hub.subscribe("a", ip="10.0.0.1")
    with pytest.raises(TooManyStreams):
        hub.subscribe("b", ip="10.0.0.1")
    hub.unsubscribe(sub)
    hub.subscribe("b", ip="10.0.0.1")


# ---- deferred: job report of another account's job; multi-recipient atomicity ----
def test_report_on_another_accounts_job_is_404(tmp_path):
    clock = Clock()
    app, *_ = make_app(tmp_path, clock)
    a = app.test_client()
    csrf_a = user_session(a)
    pair_device(a, csrf_a, clock)
    b = app.test_client()
    csrf_b = user_session(b, username="bob")
    dev_b = pair_device(b, csrf_b, clock, name="Bob")
    jid = a.post("/api/v1/messages", headers=csrf_a, json={"to": "+61412345678", "text": "hi"}).json["jobs"][0]["id"]
    r = dev_b.post(f"/api/v1/device/jobs/{jid}/report", {"state": "sent"})
    assert r.status_code == 404 and r.json["error"] == "not_found"


def test_multi_recipient_send_writes_nothing_when_the_phone_leaves_mid_request(world, monkeypatch):
    app, clock, _, c, csrf = world
    pair_device(c, csrf, clock)
    ns = app.extensions["smsgw"]
    jobs = ns.jobs
    acct = ns.repos.accounts.by_username("alice")
    dev = ns.repos.devices.list_for_account(acct.id)[0]
    real = jobs._resolve_sim

    def blocked_meanwhile(device, sim):
        ns.repos.devices.update_status(device.id, "blocked")        # between the check and the write
        return real(device, sim)
    monkeypatch.setattr(jobs, "_resolve_sim", blocked_meanwhile)
    r = c.post("/api/v1/messages", headers=csrf, json={"to": ["+61412345678", "+61412345679"], "text": "hi"})
    assert r.status_code == 409 and r.json["error"] == "device_not_connected"
    assert ns.repos.jobs.list_queued_for_device(dev.id) == []


# ---- M1 follow-up: doorbell retries after a PUBLIC_URL change ----
def test_doorbell_retry_is_skipped_after_a_public_url_change(tmp_path):
    clock = Clock()
    app, fcm, _ = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)
    pair_device(c, csrf, clock)
    ns = app.extensions["smsgw"]
    fcm.status = 503                                                # the first ring fails: a retry is due
    jid = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "hi"}).json["jobs"][0]["id"]
    assert ns.repos.jobs.get(jid).next_doorbell_ts is not None
    fcm.status = 200
    app2, fcm2, _ = make_app(tmp_path, clock, fcm=fcm, settings={"public_url": "https://other.example.com"})
    jobs2 = app2.extensions["smsgw"].jobs
    sent = len(fcm.calls)
    clock.t += 3600
    jobs2.retry_doorbell(jid, int(clock.t))
    assert len(fcm.calls) == sent                                   # never re-sealed with another server_url
    assert app2.extensions["smsgw"].repos.jobs.get(jid).next_doorbell_ts is None


def test_doorbell_retry_rings_when_the_url_is_unchanged(tmp_path):
    clock = Clock()
    app, fcm, _ = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)
    pair_device(c, csrf, clock)
    fcm.status = 503
    jid = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "hi"}).json["jobs"][0]["id"]
    fcm.status = 200
    app2, *_ = make_app(tmp_path, clock, fcm=fcm)                   # a restart with the same PUBLIC_URL
    sent = len(fcm.calls)
    app2.extensions["smsgw"].jobs.retry_doorbell(jid, int(clock.t) + 3600)
    assert len(fcm.calls) == sent + 1
    assert fcm.calls[-1][2]["message"]["data"] == fcm.calls[sent - 1][2]["message"]["data"]   # byte-identical seal
