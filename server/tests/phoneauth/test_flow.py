"""Phone sign-in end to end (spec §2, §3): start -> ring -> signed decision -> complete, and every refusal path."""
import json

import pytest

from smsgw import totp
from smsgw.api.v1_phoneauth import binding_cookie_name

from .conftest import EMAIL, SIM, Browser, PhoneWorld


def test_web_happy_path_creates_a_session(pw):
    b = pw.browser()
    r = b.start()
    assert r.status_code == 200
    assert set(r.json) == {"request_id", "number_to_match", "expires_in", "poll_secret", "poll_interval_ms"}
    assert len(r.json["request_id"]) == 22 and len(r.json["poll_secret"]) == 43 and 10 <= r.json["number_to_match"] <= 99
    assert r.json["expires_in"] == 120 and r.json["poll_interval_ms"] == 2000
    cookie = r.headers.getlist("Set-Cookie")
    assert any(c.startswith("__Host-smsgw_plogin=") and "HttpOnly" in c and "SameSite=Strict" in c and "Secure" in c
               and "Path=/" in c and "Max-Age=180" in c for c in cookie), cookie
    assert b.status().json == {"status": "pending", "expires_in": 120, "resend_in": 30}
    ring = pw.phone.last_auth()
    assert set(ring) == {"aid", "challenge_key", "exp", "m", "n", "push_id", "rid", "server_url", "st", "ts", "type", "v"}
    assert ring["type"] == "auth" and ring["rid"] == b.rid and ring["n"] == b.number and ring["aid"] == pw.acct.id
    assert ring["exp"] == ring["ts"] + 120 and ring["m"] == SIM          # email sign-in: the default SIM's number
    assert pw.phone.decide(ring).json == {"status": "approved"}
    assert b.status().json["status"] == "approved"
    r = b.complete()
    assert r.status_code == 200, r.json
    assert r.json["account"]["username"] == "alice" and r.json["csrf_token"]
    me = b.c.get("/api/v1/auth/csrf")
    assert me.status_code == 200 and me.json["csrf_token"] == r.json["csrf_token"]
    with b.c.session_transaction() as s:
        assert s["amr"] == "phone" and s["account_id"] == pw.acct.id
    assert b.status().json["status"] == "completed"
    assert b.complete().status_code in (403, 409)                       # single use (the binding cookie is cleared too)
    assert pw.audit("auth.phone.approve") and pw.audit("auth.phone.complete")


def test_every_endpoint_is_no_store(pw):
    b = pw.browser()
    r = b.start()
    assert r.headers["Cache-Control"] == "no-store"
    assert b.status().headers["Cache-Control"] == "no-store"
    assert pw.phone.dev.get("/api/v1/device/auth/pending").headers["Cache-Control"] == "no-store"


def test_mobile_identifier_carries_m_and_sim_identifies(pw):
    b = pw.browser()
    assert b.start("0400 000 009").status_code == 200                    # local format of the SIM number, DEFAULT_REGION=AU
    ring = pw.phone.last_auth()
    assert ring["m"] == SIM and ring["rid"] == b.rid
    assert pw.phone.decide(ring, mobile="+61400000001").json == {"error": "bad_mobile"}
    assert pw.phone.decide(ring).json == {"status": "approved"}


def test_wrong_number_is_a_refusal(pw):
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    wrong = 10 if ring["n"] != 10 else 11
    assert pw.phone.decide(ring, number=wrong).json == {"status": "denied"}
    assert b.status().json["status"] == "denied"
    assert b.complete().status_code == 409
    req = pw.ns.repos.login_requests.get(b.rid)
    assert req.status == "denied" and req.reason == "wrong_number"
    assert "reason" not in b.status().json                               # denied gives no reason


@pytest.mark.parametrize("reason", ["declined", "not_me"])
def test_deny(pw, reason):
    b = pw.browser()
    b.start()
    assert pw.phone.decide(decision="deny", reason=reason, uv=False).json == {"status": "denied"}
    assert pw.ns.repos.login_requests.get(b.rid).reason == reason


def test_replay_of_the_same_signed_decision_is_409(pw):
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    path = f"/api/v1/device/auth/{ring['rid']}/decision"
    body = json.dumps({"decision": "approve", "account_id": ring["aid"], "mobile": ring["m"], "state": ring["st"],
                       "chosen_number": ring["n"], "decided_ts": int(pw.clock.t), "uv": True}).encode()
    h = pw.phone.dev.headers("POST", path, body)
    assert pw.phone.dev.c.post(path, data=body, headers=h).json == {"status": "approved"}
    # Task 71 (L1): the byte-identical signed request is a replay: the generic 401 before the route runs
    r = pw.phone.dev.c.post(path, data=body, headers=h)
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}
    # the phone re-signs every attempt: the same decision sent again is 409 already_decided
    r = pw.phone.dev.c.post(path, data=body, headers=pw.phone.dev.headers("POST", path, body))
    assert r.status_code == 409 and r.json["error"] == "already_decided"


def test_bad_device_signature_is_401_and_changes_nothing(pw):
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    path = f"/api/v1/device/auth/{ring['rid']}/decision"
    body = json.dumps({"decision": "approve", "account_id": ring["aid"], "mobile": ring["m"], "state": ring["st"],
                       "chosen_number": ring["n"], "decided_ts": int(pw.clock.t), "uv": True}).encode()
    h = pw.phone.dev.headers("POST", path, b"{}")                        # signature over another body
    assert pw.phone.dev.c.post(path, data=body, headers=h).status_code == 401
    assert pw.ns.repos.login_requests.get(b.rid).status == "pending"


def test_decision_check_order(pw):
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    ph = pw.phone
    assert ph.decide(ring, decision="maybe").json == {"error": "bad_decision"}
    assert ph.decide(ring, uv="yes").json == {"error": "bad_decision"}
    assert ph.decide(ring, chosen_number=None).json == {"error": "bad_decision"}
    r = ph.decide(ring, account_id="0" * 32)
    assert r.status_code == 404
    r = ph.decide(ring, state="A" * 22)
    assert r.status_code == 422 and r.json["error"] == "bad_state"
    assert ph.decide(ring, mobile=None).json == {"error": "bad_mobile"}
    r = ph.decide(ring, decided_ts=int(pw.clock.t) - 301)
    assert r.status_code == 422 and r.json["error"] == "bad_ts"
    assert pw.ns.repos.login_requests.get(b.rid).status == "pending"        # no failure changed anything
    assert not pw.ns.repos.login_requests.target(b.rid, ph.dev.device_id).used
    assert ph.decide(ring).json == {"status": "approved"}


def test_expired_request(pw):
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    pw.clock.t += 121
    r = pw.phone.decide(ring)
    assert r.status_code == 409 and r.json["error"] == "expired"
    assert b.status().json["status"] == "expired"
    assert b.complete().status_code == 410
    pw.wait()
    assert pw.phone.bells("auth_resolved")[-1]["rid"] == b.rid          # the notification is cancelled


def test_approval_window_passes(pw):
    b = pw.browser()
    b.start()
    pw.phone.decide()
    pw.clock.t += 61
    assert b.complete().status_code == 410


def test_cancel_is_idempotent_and_rings_resolved(pw):
    b = pw.browser()
    b.start()
    pw.wait()
    assert b.cancel().json == {"ok": True}
    assert b.cancel().json == {"ok": True}
    assert b.status().json["status"] == "cancelled"
    r = pw.phone.decide(pw.phone.last_auth())
    assert r.status_code == 409 and r.json["error"] == "already_decided"
    pw.wait()
    assert pw.phone.bells("auth_resolved")[-1] == {**pw.phone.bells("auth_resolved")[-1], "rid": b.rid}


def test_one_active_request_per_account(pw):
    b1, b2 = pw.browser(), pw.browser()
    b1.start()
    first = pw.phone.last_auth()
    b2.start()
    assert b1.status().json["status"] == "superseded"
    second = pw.phone.last_auth()
    assert first["rid"] != second["rid"] and first["st"] != second["st"]
    assert pw.phone.decide(first).status_code == 409
    assert pw.phone.decide(second).json == {"status": "approved"}
    assert any(x["rid"] == first["rid"] for x in pw.phone.bells("auth_resolved"))


def test_multi_device_first_wins(pw):
    tablet = pw.second_phone(pw.user_client, pw.user_csrf, "Tablet")
    b = pw.browser()
    b.start()
    r1, r2 = pw.phone.last_auth(), tablet.last_auth()
    assert r1["rid"] == r2["rid"] and r1["st"] != r2["st"] and r1["push_id"] != r2["push_id"]
    assert tablet.decide(r2).json == {"status": "approved"}
    r = pw.phone.decide(r1)
    assert r.status_code == 409 and r.json["error"] == "already_decided"
    pw.wait()
    assert [x["rid"] for x in pw.phone.bells("auth_resolved")] == [b.rid]
    assert tablet.bells("auth_resolved") == []                         # the deciding phone needs no cancel
    assert pw.ns.repos.login_requests.get(b.rid).decided_device_id == tablet.dev.device_id
    # one device's state cannot be used by another device
    tablet2 = pw.browser()
    tablet2.start()
    rr = pw.phone.last_auth()
    assert tablet.decide(rr, state=rr["st"]).json["error"] == "bad_state"


def test_device_of_another_account_cannot_see_or_decide(pw):
    _, _, bob = pw.user("bob", "bob@example.com")
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    assert bob.dev.get(f"/api/v1/device/auth/{b.rid}").status_code == 404
    assert bob.dev.get("/api/v1/device/auth/pending").json == {"requests": []}
    assert bob.decide(ring).status_code == 404                                  # its own account id: not a target
    assert bob.decide(ring, account_id=bob_id(pw)).status_code == 404
    assert pw.ns.repos.login_requests.get(b.rid).status == "pending"


def bob_id(pw):
    return pw.ns.repos.accounts.by_username("bob").id


def test_device_view_and_pending(pw):
    b = pw.browser()
    b.c.post("/api/v1/auth/phone/start", json={"identifier": EMAIL, "client": "web"},
             headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"})
    rid = pw.ns.repos.login_requests  # noqa
    ring = pw.phone.last_auth()
    v = pw.phone.dev.get(f"/api/v1/device/auth/{ring['rid']}").json
    assert set(v) == {"request_id", "status", "client", "label", "requester", "ts", "exp", "account_id", "n", "st", "m", "server"}
    assert v["st"] == ring["st"] and v["n"] == ring["n"] and v["m"] == ring["m"] and v["status"] == "pending"
    assert v["requester"]["ua"] == "Chrome on Linux" and v["client"] == "web" and v["label"] is None
    assert v["server"] == "https://sms.example.com"
    assert pw.phone.dev.get("/api/v1/device/auth/pending").json["requests"] == [v]
    pw.phone.decide(ring)
    v2 = pw.phone.dev.get(f"/api/v1/device/auth/{ring['rid']}").json
    assert v2["status"] == "approved" and v2["st"] is None                         # st only while pending
    assert pw.phone.dev.get("/api/v1/device/auth/pending").json == {"requests": []}


def test_poll_secret_theft(pw):
    b = pw.browser()
    b.start()
    assert b.status(secret="x" * 43).status_code == 404
    assert b.status(secret="").status_code == 404
    other = pw.app.test_client()
    r = other.get(f"/api/v1/auth/phone/{b.rid}/status?poll_secret={b.secret}&X-Login-Secret={b.secret}")
    assert r.status_code == 404                                                     # a secret in the URL is ignored
    assert other.get(f"/api/v1/auth/phone/{'A' * 22}/status", headers=b.h()).status_code == 404
    pw.phone.decide()
    # the secret alone (another browser, without the binding cookie) cannot complete a web sign-in
    r = other.post(f"/api/v1/auth/phone/{b.rid}/complete", json={}, headers=b.h())
    assert r.status_code == 403 and r.json["error"] == "binding_mismatch"
    # wrong cookie
    other.set_cookie(binding_cookie_name("https://"), "nope", domain="localhost")
    assert other.post(f"/api/v1/auth/phone/{b.rid}/complete", json={}, headers=b.h()).status_code == 403
    assert b.complete(secret="y" * 43).status_code == 404
    assert b.complete().status_code == 200


def test_complete_needs_json(pw):
    b = pw.browser()
    b.start()
    pw.phone.decide()
    r = b.c.post(f"/api/v1/auth/phone/{b.rid}/complete", data="{}", headers={**b.h(), "Content-Type": "text/plain"})
    assert r.status_code == 415
    r = b.c.post(f"/api/v1/auth/phone/{b.rid}/complete", data="code=1", headers=b.h(),
                 content_type="application/x-www-form-urlencoded")
    assert r.status_code == 415
    assert b.complete().status_code == 200


def test_complete_before_approval(pw):
    b = pw.browser()
    b.start()
    r = b.complete()
    assert r.status_code == 409 and r.json["error"] == "not_approved"


# ---- TOTP (§2.4) ----
def test_totp_with_uv_true_needs_no_code(pw):
    pw.enable_totp()
    b = pw.browser()
    b.start()
    pw.phone.decide(uv=True)
    r = b.complete()
    assert r.status_code == 200 and "csrf_token" in r.json


def test_totp_with_uv_false_asks_for_the_code(pw):
    secret, codes = pw.enable_totp()
    b = pw.browser()
    b.start()
    pw.phone.decide(uv=False)
    r = b.complete()
    assert r.status_code == 200 and r.json["totp_required"] is True and r.json["email_recovery"] is False
    assert r.json["challenge"]
    assert b.status().json["status"] == "awaiting_code"
    with b.c.session_transaction() as s:
        assert "account_id" not in s
    r = b.complete({"code": "000000" if totp.code_at(secret, pw.clock.t) != "000000" else "111111"})
    assert r.status_code == 401 and r.json == {"error": "invalid credentials"}
    assert pw.ns.repos.accounts.get(pw.acct.id).failed_logins == 1                # the shared lockout counted it
    assert b.status().json["status"] == "awaiting_code"
    pw.clock.t += 30
    r = b.complete({"code": totp.code_at(secret, pw.clock.t)})
    assert r.status_code == 200 and r.json["account"]["username"] == "alice"
    assert pw.ns.repos.accounts.get(pw.acct.id).failed_logins == 0


def test_totp_recovery_code_and_email_recovery_challenge(pw):
    _, codes = pw.enable_totp()
    b = pw.browser()
    b.start()
    pw.phone.decide(uv=False)
    ch = b.complete().json["challenge"]
    r = b.c.post("/api/v1/auth/login/totp/email-recovery", json={"challenge": ch})
    assert r.status_code == 202, r.json                                             # the issued challenge works unchanged
    r = b.complete({"recovery_code": codes[0]})
    assert r.status_code == 200 and r.json["recovery_codes_remaining"] == len(codes) - 1


def test_totp_code_window_expires(pw):
    secret, _ = pw.enable_totp()
    b = pw.browser()
    b.start()
    pw.phone.decide(uv=False)
    assert b.complete().json["totp_required"]
    pw.clock.t += 301
    assert b.complete({"code": totp.code_at(secret, pw.clock.t)}).status_code == 410


def test_no_totp_account_with_uv_false_signs_in(pw):
    b = pw.browser()
    b.start()
    pw.phone.decide(uv=False)
    assert b.complete().json["account"]["username"] == "alice"


# ---- extension (§3.1, D18) ----
def test_extension_token_issuance_replace_and_self_revoke(pw):
    b = pw.browser()
    assert b.start(client="extension", label="Firefox on Linux").headers.get("Set-Cookie") is None
    v = pw.phone.dev.get(f"/api/v1/device/auth/{b.rid}").json
    assert v["client"] == "extension" and v["label"] == "Firefox on Linux"
    pw.phone.decide()
    r = b.complete()
    assert r.status_code == 200
    assert set(r.json) == {"token", "token_id", "scopes", "label"}
    assert r.json["token"].startswith("smsgw_") and r.json["scopes"] == ["read", "send"]
    assert r.json["label"] == "Browser extension (Firefox on Linux)"
    tok = {"Authorization": "Bearer " + r.json["token"]}
    c = pw.app.test_client()
    assert c.get("/api/v1/devices", headers=tok).status_code == 200
    # a second sign-in replaces the first token
    b2 = pw.browser()
    b2.start(client="extension", label="Firefox on Linux")
    pw.phone.decide()
    r2 = b2.complete({"replaces_token": r.json["token"]})
    assert c.get("/api/v1/devices", headers=tok).status_code == 401
    tok2 = {"Authorization": "Bearer " + r2.json["token"]}
    assert c.delete("/api/v1/tokens/current", headers=tok2).json == {"ok": True}
    assert c.get("/api/v1/devices", headers=tok2).status_code == 401
    assert c.delete("/api/v1/tokens/current", headers=tok2).status_code == 401
    # session without a token: 401 (and CSRF applies first)
    assert pw.user_client.delete("/api/v1/tokens/current").status_code == 403
    assert pw.user_client.delete("/api/v1/tokens/current", headers=pw.user_csrf).status_code == 401


def test_extension_token_cap(pw):
    tokens = []
    for i in range(11):
        b = pw.browser()
        pw.clock.t += 400                               # past the hourly ring cap window pieces and request expiry
        assert b.start(client="extension", label=f"Chrome {i}").status_code == 200
        assert pw.phone.decide().json == {"status": "approved"}
        tokens.append(b.complete().json)
    live = [t for t in pw.ns.repos.tokens.list_for_account(pw.acct.id) if not t.revoked]
    assert len(live) == 10 and tokens[0]["token_id"] not in {t.id for t in live}
    assert pw.audit("token.revoke.cap")


def test_bad_label_and_client(pw):
    b = pw.browser()
    assert b.start(label="x").json == {"error": "bad_label"}                       # web may not put text on the phone
    assert b.start(client="extension", label="<script>").json == {"error": "bad_label"}
    assert b.start(client="extension", label="a" * 41).json == {"error": "bad_label"}
    assert b.start(client="cli").json == {"error": "bad_client"}
    assert b.start("not a number").json == {"error": "invalid_identifier"}
    assert b.start("a" * 250 + "@x.io").json == {"error": "invalid_identifier"}


def test_disabled_feature_is_404(tmp_path):
    w = PhoneWorld(tmp_path, phone_signin_enabled=False)
    b = w.browser()
    r = b.start()
    assert r.status_code == 404 and r.json == {"error": "phone_signin_disabled"}
    assert w.app.test_client().get("/api/v1/auth/methods").json == {"password": True, "google": False, "phone": False}
    assert w.app.test_client().get(f"/api/v1/auth/phone/{'A' * 22}/status").status_code == 404
    assert w.phone.dev.get("/api/v1/device/auth/pending").json == {"requests": []}
    assert w.fcm.calls == [] or all(open_type(w, c) != "auth" for c in w.fcm.calls)


def open_type(w, call):
    from smsgw.crypto.doorbell import open_doorbell
    return open_doorbell(w.phone.dev.push_key, call[2]["message"]["data"])["type"]


def test_methods_when_enabled(pw):
    assert pw.app.test_client().get("/api/v1/auth/methods").json == {"password": True, "google": False, "phone": True}


def test_admins_and_password_login_unchanged(pw):
    # administrators never match; password login of alice still works while a request is pending
    b = pw.browser()
    r = b.start("boss@example.com")
    assert r.status_code == 200
    assert pw.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": "correct horse battery"}
                                     ).status_code == 200


def test_setup_required(tmp_path):
    from e2e_helpers import make_app
    from jobs.conftest import Clock
    app, *_ = make_app(tmp_path, Clock(), settings={"phone_signin_enabled": True})
    r = app.test_client().post("/api/v1/auth/phone/start", json={"identifier": EMAIL, "client": "web"})
    assert r.status_code == 409 and r.json["error"] == "setup_required"


def test_http_public_url_uses_plain_cookie_name(tmp_path):
    w = PhoneWorld(tmp_path, public_url="http://sms.local:8080")
    r = w.browser().start()
    c = r.headers.get("Set-Cookie")
    assert c.startswith("smsgw_plogin=") and "Secure" not in c and "SameSite=Strict" in c


def test_purge_after_24h(pw):
    b = pw.browser()
    b.start()
    pw.clock.t += 86401
    assert pw.pa.purge(pw.clock.t) == 1
    assert pw.ns.repos.login_requests.get(b.rid) is None
