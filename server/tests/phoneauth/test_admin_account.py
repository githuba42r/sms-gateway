"""Admin setting (§3.4, §4.3), the account mobile number (§3.3, §4.2), the SIM login index (D5) and the login page (§4.1)."""
import re

from sqlalchemy import select

from e2e_helpers import USER_PW, make_app
from jobs.conftest import Clock
from smsgw.db import schema as s

from .conftest import EMAIL, SIM, PhoneWorld


def _no_fcm(tmp_path):
    return PhoneWorld(tmp_path, phone_signin_enabled=False, fcm_service_account=None)


def test_admin_toggle_counts_and_audit(tmp_path):
    w = PhoneWorld(tmp_path, phone_signin_enabled=False)
    w.pa.set_account_mobile(w.acct, "+61412345678")
    g = w.admin.get("/api/v1/admin/auth").json
    assert g["phone_signin_enabled"] is False and g["phone_signin_ready"] is True
    assert g["phone_signin_counts"] == {"users_with_email": 1, "users_with_mobile_field": 1, "users_with_sim_number": 1,
                                        "users_with_approving_phone": 1}
    assert w.app.test_client().get("/login").get_data(as_text=True).count('data-phone="1"') == 0
    r = w.admin.put("/api/v1/admin/auth", json={"phone_signin_enabled": True}, headers=w.acsrf)
    assert r.status_code == 200 and r.json["phone_signin_enabled"] is True
    e = [x for x in w.ns.repos.audit.list(limit=50) if x.action == "settings.auth.update"][0]
    assert e.detail == "fields=phone_signin_enabled"
    assert w.app.test_client().get("/api/v1/auth/methods").json["phone"] is True
    html = w.app.test_client().get("/login").get_data(as_text=True)
    assert 'data-phone="1"' in html and 'id="panel-phone"' in html and "phonelogin.js" in html
    items = {i["id"]: i for i in w.admin.get("/api/v1/admin/setup-status").json["items"]}
    assert items["phone_signin"]["state"] == "complete" and items["phone_signin"]["kind"] == "optional"
    # users cannot reach it
    assert w.user_client.put("/api/v1/admin/auth", json={"phone_signin_enabled": False}, headers=w.user_csrf).status_code == 403


def test_admin_toggle_needs_push(tmp_path):
    w = _no_fcm(tmp_path)
    assert w.admin.get("/api/v1/admin/auth").json["phone_signin_ready"] is False
    r = w.admin.put("/api/v1/admin/auth", json={"phone_signin_enabled": True}, headers=w.acsrf)
    assert r.status_code == 422 and r.json["error"] == "push_not_configured"
    assert w.admin.put("/api/v1/admin/auth", json={"phone_signin_enabled": False}, headers=w.acsrf).status_code == 200


def test_env_enabled_but_no_push_is_not_offered(tmp_path):
    w = PhoneWorld(tmp_path, fcm_service_account=None)
    assert w.app.test_client().get("/api/v1/auth/methods").json["phone"] is False
    assert w.browser().start().status_code == 404


def test_counts_only_never_identifiers(pw):
    pw.pa.set_account_mobile(pw.acct, "+61412345678")
    text = pw.admin.get("/api/v1/admin/auth").get_data(as_text=True)
    for bad in (EMAIL, "412345678", "400000009", "alice"):
        assert bad not in text


def test_mobile_set_clear_reauth_unique_encrypted(pw):
    c, h = pw.user_client, pw.user_csrf
    g = c.get("/api/v1/account/mobile").json
    assert g == {"mobile": None, "phone_signin": {"enabled": True, "sim_numbers_known": 1,
                                                  "approving_devices": [{"id": pw.phone.dev.device_id, "name": "alice-phone"}]}}
    r = c.put("/api/v1/account/mobile", json={"mobile": "0412 345 678", "password": "wrong"}, headers=h)
    assert r.status_code == 403 and r.json["error"] == "invalid_credentials"
    r = c.put("/api/v1/account/mobile", json={"mobile": "nope", "password": USER_PW}, headers=h)
    assert r.status_code == 422 and r.json["error"] == "invalid"
    r = c.put("/api/v1/account/mobile", json={"mobile": "0412 345 678", "password": USER_PW}, headers=h)
    assert r.status_code == 200 and r.json["mobile"] == "+61412345678"
    with pw.ns.engine.connect() as conn:
        row = conn.execute(select(s.accounts.c.mobile_enc, s.accounts.c.mobile_bidx).where(s.accounts.c.id == pw.acct.id)).first()
    assert b"412345678" not in row[0] and len(row[1]) == 64 and "412345678" not in row[1]
    assert pw.audit("account.mobile.set")[0].detail is None
    # unique per server
    bc, bh, _ = pw.user("bob", "bob@example.com")
    r = bc.put("/api/v1/account/mobile", json={"mobile": "+61412345678", "password": USER_PW}, headers=bh)
    assert r.status_code == 409 and r.json["error"] == "number_registered_elsewhere"            # Task 74b
    assert r.json["message"] == "This phone number is already registered on another account. Contact the server administrator."
    # clear (re-auth again)
    assert c.delete("/api/v1/account/mobile", json={"password": "wrong"}, headers=h).status_code == 403
    r = c.delete("/api/v1/account/mobile", json={"password": USER_PW}, headers=h)
    assert r.status_code == 200 and r.json["mobile"] is None
    assert pw.audit("account.mobile.clear")
    assert bc.put("/api/v1/account/mobile", json={"mobile": "+61412345678", "password": USER_PW}, headers=bh).status_code == 200


def test_mobile_needs_code_with_totp_and_is_rate_limited(pw):
    from smsgw import totp
    secret, _ = pw.enable_totp()
    c, h = pw.user_client, pw.user_csrf
    assert c.put("/api/v1/account/mobile", json={"mobile": "+61412345678", "password": USER_PW}, headers=h).status_code == 403
    pw.clock.t += 30
    r = c.put("/api/v1/account/mobile", json={"mobile": "+61412345678", "password": USER_PW,
                                             "code": totp.code_at(secret, pw.clock.t)}, headers=h)
    assert r.status_code == 200
    codes = []
    for i in range(5):
        pw.clock.t += 30
        codes.append(c.put("/api/v1/account/mobile", json={"mobile": f"+6141234567{i}", "password": USER_PW,
                                                          "code": totp.code_at(secret, pw.clock.t)}, headers=h).status_code)
    assert codes[:4] == [200] * 4 and codes[4] == 429


def test_mobile_routes_are_user_only_and_session_only(pw):
    r = pw.admin.get("/api/v1/account/mobile")
    assert r.status_code == 403 and r.json["error"] == "admin_cannot_use_user_features"
    tok = pw.user_client.post("/api/v1/tokens", headers=pw.user_csrf, json={"scopes": ["read"], "label": "t"}).json["token"]
    assert pw.app.test_client().get("/api/v1/account/mobile", headers={"Authorization": "Bearer " + tok}).status_code == 401
    assert pw.user_client.put("/api/v1/account/mobile", json={"mobile": "+61412345678", "password": USER_PW}).status_code == 403


def test_sim_login_bidx_written_on_register_and_heartbeat(pw):
    crypto = pw.ns.services.crypto
    sims = pw.ns.repos.devices.list_sims(pw.phone.dev.device_id)
    assert sims[0].login_bidx == crypto.login_bidx(SIM)
    pw.phone.heartbeat(sims=[{"subscription_id": 1, "number": "0400 555 666", "label": "M"},
                             {"subscription_id": 2, "number": "", "label": "No number"}])
    sims = pw.ns.repos.devices.list_sims(pw.phone.dev.device_id)
    assert sims[0].login_bidx == crypto.login_bidx("+61400555666") and sims[1].login_bidx is None


def test_backfill_at_start(tmp_path):
    w = PhoneWorld(tmp_path)
    with w.ns.engine.begin() as c:
        c.execute(s.sims.update().values(login_bidx=None))
    from smsgw.loginindex import backfill_sims
    with w.ns.engine.begin() as c:
        assert backfill_sims(c, w.ns.services.crypto, "AU") == 1
    assert w.ns.repos.devices.list_sims(w.phone.dev.device_id)[0].login_bidx == w.ns.services.crypto.login_bidx(SIM)


def test_heartbeat_caps_drive_approving(pw):
    assert "phone_auth" in pw.user_client.get("/api/v1/devices").json["devices"][0]["caps"]
    pw.phone.heartbeat(caps=[])
    assert pw.user_client.get("/api/v1/account/mobile").json["phone_signin"]["approving_devices"] == []
    r = pw.browser().start()
    assert pw.ns.repos.login_requests.get(r.json["request_id"]).account_id is None


def test_login_page_enabled_markup(pw):
    html = pw.app.test_client().get("/login").get_data(as_text=True)
    assert re.search(r'<div role="tablist" aria-label="Sign-in method" id="login-tabs" class="seg-tabs" hidden>', html)
    assert re.search(r'<div id="panel-phone" class="login-panel" hidden>', html)
    pwd = html[html.index('id="panel-password"'):]
    assert 'id="login-form"' in pwd and 'id="totp-form"' in pwd
    assert 'autocomplete="username"' in html[html.index('id="phone-form"'):html.index('id="phone-wait"')]
    assert 'class="match-number"' in html and "Administrators sign in on the Password tab." in html
    assert "No notification? Open the SMS Gateway app on your phone." in html


def test_login_page_disabled_is_as_before(tmp_path):
    w = PhoneWorld(tmp_path, phone_signin_enabled=False)
    html = w.app.test_client().get("/login").get_data(as_text=True)
    for gone in ("login-tabs", "panel-phone", "panel-password", "phoneflow.js", "phonelogin.js", "data-phone"):
        assert gone not in html


def test_security_page_card_only_for_users(pw):
    assert 'id="phone-card"' in pw.user_client.get("/account/security").get_data(as_text=True)
    assert 'id="phone-card"' not in pw.admin.get("/account/security").get_data(as_text=True)


def test_enabled_pages_pass_the_icon_lint(pw):
    from web.test_icon_lint import lint_html
    problems = lint_html(pw.app.test_client().get("/login").get_data(as_text=True), "/login (phone)")
    problems += lint_html(pw.user_client.get("/account/security").get_data(as_text=True), "/account/security")
    problems += lint_html(pw.admin.get("/admin/auth").get_data(as_text=True), "/admin/auth")
    assert problems == []


def test_password_tab_holds_the_google_button(pw):
    cfg = {"apiKey": "AIzaSyDUMMYKEY-12345", "authDomain": "proj-x.firebaseapp.com", "appId": "1:123456:web:abcdef",
           "projectId": "proj-x"}
    r = pw.admin.put("/api/v1/admin/auth", json={"project_id": "proj-x", "web_config": cfg, "firebase_enabled": True},
                     headers=pw.acsrf)
    assert r.status_code == 200, r.json
    from smsgw.api.web import firebase_sdk_available
    if not firebase_sdk_available():
        import pytest
        pytest.skip("Firebase SDK not vendored")
    html = pw.app.test_client().get("/login").get_data(as_text=True)
    pwd = html[html.index('id="panel-password"'):]
    assert 'id="google-signin"' in pwd and 'id="password-reveal"' in pwd and 'id="login-form"' in pwd
    assert 'id="google-signin"' not in html[:html.index('id="panel-password"')]
    assert pw.app.test_client().get("/api/v1/auth/methods").json == {"password": True, "google": True, "phone": True}
