import re

import pytest

from smsgw import totp
from smsgw.db.repos import Account

PW = "correct horse battery"
CODE_RE = re.compile(r"^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{5}-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{5}$")


def boss(app):
    return app.extensions["smsgw"].repos.accounts.by_username("boss")


def enrol(c, csrf, clock):
    b = c.post("/api/v1/account/totp/begin", headers=csrf)
    assert b.status_code == 200, b.json
    secret = b.json["secret"]
    r = c.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": totp.code_at(secret, clock.t)})
    assert r.status_code == 200, r.json
    clock.t += 30                    # next login must use a fresh step
    return secret, r.json["recovery_codes"]


def first_step(app, c, clock):
    r = c.post("/api/v1/auth/login", json={"username": "boss", "password": PW})
    assert r.status_code == 200 and r.json["totp_required"] is True, r.json
    return r.json["challenge"]


def test_enrolment_not_active_until_confirmed(env, clock):
    app, c, csrf = env
    b = c.post("/api/v1/account/totp/begin", headers=csrf)
    assert b.status_code == 200
    assert re.fullmatch(r"[A-Z2-7]{32}", b.json["secret"])
    assert b.json["otpauth_uri"].startswith("otpauth://totp/") and b.json["secret"] in b.json["otpauth_uri"]
    assert "recovery_codes" not in b.json
    a = boss(app)
    assert a.totp_enabled is False and a.totp_secret_enc          # pending, not active
    other = app.test_client()
    assert other.post("/api/v1/auth/login", json={"username": "boss", "password": PW}).json.get("totp_required") is None
    bad = c.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": "000000"})
    assert bad.status_code == 422 and boss(app).totp_enabled is False
    ok = c.post("/api/v1/account/totp/confirm", headers=csrf,
                json={"code": totp.code_at(b.json["secret"], clock.t)})
    assert ok.status_code == 200
    assert len(ok.json["recovery_codes"]) == 10 and all(CODE_RE.match(x) for x in ok.json["recovery_codes"])
    assert boss(app).totp_enabled is True
    assert c.post("/api/v1/account/totp/begin", headers=csrf).status_code == 409   # already enabled
    assert c.post("/api/v1/account/totp/confirm", headers={}, json={}).status_code == 403   # csrf


def test_secret_encrypted_at_rest(env, clock):
    app, c, csrf = env
    secret, codes = enrol(c, csrf, clock)
    a = boss(app)
    ns = app.extensions["smsgw"]
    assert isinstance(a.totp_secret_enc, bytes) and secret.encode() not in a.totp_secret_enc
    assert ns.services.crypto.decrypt(a.totp_secret_enc, a.id.encode() + b":totp").decode() == secret
    with pytest.raises(Exception):
        ns.services.crypto.decrypt(a.totp_secret_enc, b"other:totp")
    blob = a.recovery_hashes or ""
    assert blob and not any(x in blob for x in codes) and not any(x.replace("-", "") in blob for x in codes)
    sec = c.get("/api/v1/account/security")
    assert secret not in sec.get_data(as_text=True)
    assert sec.json == {"applicable": True, "totp_enabled": True, "recovery_codes_remaining": 10, "pending": False}


def test_login_requires_second_step_when_enabled(env, clock):
    app, c, csrf = env
    secret, _ = enrol(c, csrf, clock)
    anon = app.test_client()
    ch = first_step(app, anon, clock)
    assert "Set-Cookie" not in anon.post("/api/v1/auth/login", json={"username": "boss", "password": PW}).headers
    assert anon.get("/api/v1/admin/accounts").status_code == 401          # half-login grants nothing
    assert anon.get("/api/v1/auth/csrf").status_code == 401
    assert anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": "000000"}).status_code == 401
    r = anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": totp.code_at(secret, clock.t)})
    assert r.status_code == 200 and r.json["csrf_token"] and r.json["account"]["username"] == "boss"
    assert anon.get("/api/v1/admin/accounts").status_code == 200
    # garbage / tampered / missing challenge
    for bad in ("", "x.y", ch[:-2] + "AA", ch + "x", None):
        t = app.test_client().post("/api/v1/auth/login/totp", json={"challenge": bad, "code": totp.code_at(secret, clock.t + 30)})
        assert t.status_code == 401, bad


def test_challenge_expires_and_requires_enabled_totp(env, clock):
    app, c, csrf = env
    secret, _ = enrol(c, csrf, clock)
    anon = app.test_client()
    ch = first_step(app, anon, clock)
    clock.t += 301
    r = anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": totp.code_at(secret, clock.t)})
    assert r.status_code == 401 and r.json["error"] == "challenge_expired"
    ch2 = first_step(app, anon, clock)
    app.extensions["smsgw"].repos.accounts.disable_totp(boss(app).id)
    r = anon.post("/api/v1/auth/login/totp", json={"challenge": ch2, "code": totp.code_at(secret, clock.t)})
    assert r.status_code == 401


def test_totp_code_cannot_be_replayed(env, clock):
    app, c, csrf = env
    secret, _ = enrol(c, csrf, clock)
    a1, a2 = app.test_client(), app.test_client()
    code = totp.code_at(secret, clock.t)
    assert a1.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a1, clock), "code": code}).status_code == 200
    assert a2.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a2, clock), "code": code}).status_code == 401


def test_recovery_code_single_use(env, clock):
    app, c, csrf = env
    secret, codes = enrol(c, csrf, clock)
    a1 = app.test_client()
    r = a1.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a1, clock), "recovery_code": codes[2]})
    assert r.status_code == 200 and r.json["recovery_codes_remaining"] == 9
    a2 = app.test_client()
    assert a2.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a2, clock),
                                                    "recovery_code": codes[2]}).status_code == 401
    a3 = app.test_client()
    r = a3.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a3, clock),
                                                 "recovery_code": codes[5].lower()})
    assert r.status_code == 200 and r.json["recovery_codes_remaining"] == 8
    assert a3.get("/api/v1/account/security").json["recovery_codes_remaining"] == 8
    # a normal totp login does not report recovery info
    a4 = app.test_client()
    r = a4.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a4, clock),
                                                 "code": totp.code_at(secret, clock.t)})
    assert r.status_code == 200 and "recovery_codes_remaining" not in r.json


def test_totp_failures_share_lockout(env, clock):
    app, c, csrf = env
    secret, _ = enrol(c, csrf, clock)
    anon = app.test_client()
    ch = first_step(app, anon, clock)
    for _ in range(5):
        assert anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": "000000"}).status_code == 401
    acct = boss(app)
    assert acct.locked_until is not None and acct.failed_logins >= 5
    good = totp.code_at(secret, clock.t)
    assert anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": good}).status_code == 401
    assert app.test_client().post("/api/v1/auth/login", json={"username": "boss", "password": PW}).status_code == 401
    clock.t += 901
    ch = first_step(app, anon, clock)
    r = anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": totp.code_at(secret, clock.t)})
    assert r.status_code == 200


def test_password_success_does_not_reset_counter_when_totp_enabled(env, clock):
    app, c, csrf = env
    enrol(c, csrf, clock)
    anon = app.test_client()
    # 3 bad passwords + 2 bad codes lock the account (same counter)
    for _ in range(3):
        assert anon.post("/api/v1/auth/login", json={"username": "boss", "password": "wrong-wrong"}).status_code == 401
    ch = first_step(app, anon, clock)
    for _ in range(2):
        anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": "000000"})
    assert boss(app).locked_until is not None
    clock.t += 901
    # a correct password must not wipe earlier code failures
    ch = first_step(app, anon, clock)
    for _ in range(4):
        anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": "000000"})
    first_step(app, anon, clock)
    assert boss(app).failed_logins == 4
    anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": "000000"})
    assert boss(app).locked_until is not None


def test_totp_step_shares_login_rate_limit(env, clock):
    app, c, csrf = env
    enrol(c, csrf, clock)
    anon = app.test_client()
    # the fixture's own login already used 1 of the 20/min budget, first_step uses another
    ch = first_step(app, anon, clock)
    codes = [anon.post("/api/v1/auth/login/totp", json={"challenge": ch, "code": "000000"}).status_code
             for _ in range(20)]
    assert codes[:18] == [401] * 18 and codes[18:] == [429, 429]


def test_disable_requires_password_and_code(env, clock):
    app, c, csrf = env
    secret, codes = enrol(c, csrf, clock)
    url = "/api/v1/account/totp/disable"
    good = totp.code_at(secret, clock.t)
    assert c.post(url, headers=csrf, json={"password": "nope-nope-nope", "code": good}).status_code == 403
    assert c.post(url, headers=csrf, json={"password": PW, "code": "000000"}).status_code == 403
    assert c.post(url, headers=csrf, json={"password": PW}).status_code in (400, 403)
    assert c.post(url, json={"password": PW, "code": good}).status_code == 403           # no csrf
    assert boss(app).totp_enabled is True
    assert boss(app).failed_logins == 3                                                 # failures counted
    r = c.post(url, headers=csrf, json={"password": PW, "code": good})
    assert r.status_code == 200
    a = boss(app)
    assert a.totp_enabled is False and a.totp_secret_enc is None and not a.recovery_hashes
    assert app.test_client().post("/api/v1/auth/login", json={"username": "boss", "password": PW}).json.get("account")


def test_regenerate_recovery_codes_needs_password_and_code(env, clock):
    app, c, csrf = env
    secret, old = enrol(c, csrf, clock)
    url = "/api/v1/account/totp/recovery-codes"
    assert c.post(url, headers=csrf, json={"password": "x" * 10, "code": totp.code_at(secret, clock.t)}).status_code == 403
    r = c.post(url, headers=csrf, json={"password": PW, "code": totp.code_at(secret, clock.t)})
    assert r.status_code == 200 and len(r.json["recovery_codes"]) == 10
    assert not set(r.json["recovery_codes"]) & set(old)
    a = app.test_client()
    assert a.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, a, clock),
                                                   "recovery_code": old[0]}).status_code == 401
    b = app.test_client()
    assert b.post("/api/v1/auth/login/totp", json={"challenge": first_step(app, b, clock),
                                                   "recovery_code": r.json["recovery_codes"][0]}).status_code == 200


def test_enrolment_not_applicable_for_firebase_accounts(env):
    app, _, _ = env
    ns = app.extensions["smsgw"]
    fb = ns.repos.accounts.create("firebase:uid9", status="active", external_id="uid9")
    c = app.test_client()
    with c.session_transaction() as s:
        s["account_id"], s["csrf"] = fb.id, "tok"
    h = {"X-CSRF-Token": "tok"}
    assert c.get("/api/v1/account/security").status_code == 404
    for p in ("begin", "confirm", "disable", "recovery-codes"):
        assert c.post(f"/api/v1/account/totp/{p}", headers=h, json={}).status_code == 404, p
    page = c.get("/account/security")
    assert page.status_code == 200 and "not available" in page.get_data(as_text=True)


def test_security_endpoints_need_session(env):
    app, _, _ = env
    anon = app.test_client()
    assert anon.get("/api/v1/account/security").status_code == 401
    assert anon.post("/api/v1/account/totp/begin").status_code in (401, 403)
    assert anon.get("/account/security").status_code == 302


def test_security_page_renders_clean_and_linked(env):
    app, c, _ = env
    r = c.get("/account/security")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "qrdraw.js" in html and "vendor/qrcode.js" in html
    assert 'href="/account/security"' in c.get("/").get_data(as_text=True)
    assert "<script>" not in html


def test_setup_page_offers_security_and_cli(tmp_path, clock):
    from e2e_helpers import make_app
    app, *_ = make_app(tmp_path, clock)
    html = app.test_client().get("/setup").get_data(as_text=True)
    assert 'href="/account/security"' in html and "python -m smsgw admin reset-password" in html
