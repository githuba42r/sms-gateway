"""Authentication settings (Firebase + signup policy), Google sign-in plumbing, CSP."""
import re

import pytest

from smsgw.api import web

CFG = {"apiKey": "AIzaSyDUMMYKEY-12345", "authDomain": "proj-x.firebaseapp.com", "appId": "1:123456:web:abcdef",
       "projectId": "proj-x"}


def _verifier(claims):
    def v(token, request, audience):
        if token != "good":
            raise ValueError("bad")
        return {"aud": audience, **claims}
    return v


@pytest.fixture
def sdk(monkeypatch):
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)


def _enable(env, **over):
    body = {"firebase_enabled": True, "project_id": "proj-x", "web_config": CFG}
    body.update(over)
    return env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json=body)


def test_auth_settings_apply_without_restart(env):
    a, h = env.admin, env.acsrf
    g = a.get("/api/v1/admin/auth").json
    assert g["firebase_enabled"] is False and g["local_login_enabled"] is True
    assert g["signup_enabled"] is True and g["signup_requires_approval"] is False   # env defaults of the fixture
    anon = env.app.test_client()
    assert anon.get("/signup").status_code == 200
    r = a.put("/api/v1/admin/auth", headers=h, json={"signup_enabled": False, "signup_requires_approval": True})
    assert r.status_code == 200 and r.json["signup_enabled"] is False
    assert anon.get("/signup").status_code == 404
    assert anon.post("/api/v1/auth/signup", json={"username": "z", "email": "z@example.com",
                                                  "password": "correct horse battery"}).status_code == 403
    a.put("/api/v1/admin/auth", headers=h, json={"signup_enabled": True})
    r = anon.post("/api/v1/auth/signup", json={"username": "z", "email": "z@example.com",
                                               "password": "correct horse battery"})
    assert r.status_code == 201 and r.json["status"] == "pending"           # approval policy applied live
    # firebase config on/off applies live too
    assert anon.get("/api/v1/auth/firebase-config").json == {"enabled": False}
    assert _enable(env).status_code == 200
    assert anon.get("/api/v1/auth/firebase-config").json["enabled"] is True
    a.put("/api/v1/admin/auth", headers=h, json={"firebase_enabled": False})
    assert anon.get("/api/v1/auth/firebase-config").json == {"enabled": False}


def test_auth_settings_validation(env):
    a, h = env.admin, env.acsrf
    assert _enable(env, project_id="Bad Project!").status_code == 422
    assert _enable(env, web_config={**CFG, "projectId": "other-proj"}).status_code == 422
    assert _enable(env, web_config={**CFG, "authDomain": "evil.com/x"}).status_code == 422
    assert _enable(env, web_config={**CFG, "authDomain": "a.com;script-src *"}).status_code == 422
    bad = dict(CFG)
    del bad["apiKey"]
    assert _enable(env, web_config=bad).status_code == 422
    assert a.put("/api/v1/admin/auth", headers=h, json={"firebase_enabled": True}).status_code == 422  # not configured
    assert a.put("/api/v1/admin/auth", headers=h, json={}).status_code == 422
    assert a.put("/api/v1/admin/auth", headers=h, json={"signup_enabled": "yes"}).status_code == 422
    assert a.get("/api/v1/admin/auth").json["firebase_enabled"] is False        # nothing stored by failures


def test_local_login_cannot_be_disabled(env):
    r = env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json={"local_login_enabled": False})
    assert r.status_code == 422 and r.json["error"] == "local_login_cannot_be_disabled"
    _enable(env)
    assert env.admin.get("/api/v1/admin/auth").json["local_login_enabled"] is True
    anon = env.app.test_client()
    assert anon.post("/api/v1/auth/login", json={"username": "boss", "password": "correct horse battery"}).status_code == 200


def test_firebase_config_endpoint_public_fields_only(env):
    _enable(env, web_config={**CFG, "messagingSenderId": "123456", "extra": "ignored"})
    r = env.app.test_client().get("/api/v1/auth/firebase-config")
    assert r.status_code == 200
    assert r.json == {"enabled": True, "config": {**CFG, "messagingSenderId": "123456"}}
    env.ns.repos.settings.set("fcm_service_account", "x")
    assert "private" not in r.get_data(as_text=True).lower()


def test_firebase_login_uses_settings_project_id(tmp_path):
    from e2e_helpers import make_app
    from jobs.conftest import Clock
    from admin.conftest import Env
    env = Env(tmp_path)
    env.ns.services.firebase._verifier = _verifier({"user_id": "uid-1", "email": "g@example.com", "email_verified": True})
    anon = env.app.test_client()
    assert anon.post("/api/v1/auth/login/firebase", json={"id_token": "good"}).status_code == 401   # disabled
    _enable(env)
    r = anon.post("/api/v1/auth/login/firebase", json={"id_token": "good"})
    assert r.status_code == 200 and r.json["csrf_token"]
    acct = env.ns.repos.accounts.by_external_id("uid-1")
    assert acct and acct.status == "active" and acct.password_hash is None        # signup open, no approval
    anon = env.app.test_client()                     # (a session cookie would demand a CSRF token)
    assert anon.post("/api/v1/auth/login/firebase", json={"id_token": "bad"}).status_code == 401
    # switching the project id applies at once: the verifier now sees the new audience
    seen = []
    def spy(token, request, audience):
        seen.append(audience); return {"aud": audience, "user_id": "uid-1"}
    env.ns.services.firebase._verifier = spy
    env.admin.put("/api/v1/admin/auth", headers=env.acsrf,
                  json={"project_id": "proj-y", "web_config": {**CFG, "projectId": "proj-y"}})
    anon.post("/api/v1/auth/login/firebase", json={"id_token": "good"})
    assert seen == ["proj-y"]
    # blocked cloud users get the generic error
    env.ns.repos.accounts.set_status(acct.id, "disabled")
    assert anon.post("/api/v1/auth/login/firebase", json={"id_token": "good"}).status_code == 401


def test_firebase_login_respects_signup_policy(env):
    env.ns.services.firebase._verifier = _verifier({"user_id": "uid-2"})
    _enable(env, signup_enabled=False)
    anon = env.app.test_client()
    r = anon.post("/api/v1/auth/login/firebase", json={"id_token": "good"})
    assert r.status_code == 403 and r.json["error"] == "signup_disabled"
    env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json={"signup_enabled": True, "signup_requires_approval": True})
    r = anon.post("/api/v1/auth/login/firebase", json={"id_token": "good"})
    assert r.status_code == 403 and r.json["error"] == "pending_approval"


STRICT = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
          "frame-ancestors 'none'")


def test_csp_strict_everywhere_except_login_when_firebase_enabled(env, sdk):
    anon = env.app.test_client()
    pages = ["/login", "/signup", "/setup", "/healthz", "/static/app.js", "/invite/" + "a" * 30]
    for p in pages:                                                   # firebase off: strict everywhere
        assert anon.get(p).headers["Content-Security-Policy"] == STRICT, p
    assert _enable(env).status_code == 200
    login = anon.get("/login")
    csp = login.headers["Content-Security-Policy"]
    assert "connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com" in csp
    assert "frame-src https://proj-x.firebaseapp.com https://accounts.google.com" in csp
    assert "script-src 'self';" in csp and "unsafe" not in csp and "*" not in csp
    assert csp.startswith("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; ")
    for p in pages[1:] + ["/account/security"]:
        assert anon.get(p).headers["Content-Security-Policy"] == STRICT, p
    assert env.admin.get("/admin/users").headers["Content-Security-Policy"] == STRICT
    html = login.get_data(as_text=True)
    assert 'id="google-signin"' in html and "vendor/firebase/" in html
    assert "googleapis" not in html and "gstatic" not in html                 # never loads from a CDN
    # enabled but the SDK is not vendored: no button, no relaxation
    web.firebase_sdk_available = lambda: False
    r = anon.get("/login")
    assert r.headers["Content-Security-Policy"] == STRICT and 'id="google-signin"' not in r.get_data(as_text=True)


def test_csp_strict_when_firebase_disabled_even_if_sdk_present(env, sdk):
    _enable(env)
    env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json={"firebase_enabled": False})
    r = env.app.test_client().get("/login")
    assert r.headers["Content-Security-Policy"] == STRICT and "google-signin" not in r.get_data(as_text=True)


def test_login_js_has_no_inline_script_and_page_flags_google(env, sdk):
    _enable(env)
    html = env.app.test_client().get("/login").get_data(as_text=True)
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert "data-firebase-config" not in html          # config is fetched from the API, not embedded


def test_admin_auth_page_warns_when_sdk_not_vendored(env, monkeypatch):
    assert "not vendored" not in env.admin.get("/admin/auth").get_data(as_text=True)
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: False)
    html = env.admin.get("/admin/auth").get_data(as_text=True)
    assert "Firebase JS SDK not vendored" in html and "vendor_firebase.sh" in html


# ---- IDENTITY_PROVIDER / legacy key are live config, not dead ----
def _cfgobj(tmp_path, **env):
    import dataclasses
    from e2e_helpers import make_settings
    from smsgw.authconfig import AuthConfig
    from smsgw.db.engine import make_engine, run_migrations
    from smsgw.db.sql_repos import build_repos
    st = dataclasses.replace(make_settings(tmp_path), **env)
    run_migrations(st.database_url)
    repos = build_repos(make_engine(st.database_url))
    return AuthConfig(repos.settings, st, st.firebase_project_id), repos


WEB = '{"apiKey":"AIzaSyDUMMYKEY-12345","authDomain":"p-proj1.firebaseapp.com","appId":"1:123456:web:abcdef","projectId":"p-proj1"}'


def test_env_defaults_enable_firebase_only_with_identity_provider_firebase(tmp_path):
    a, repos = _cfgobj(tmp_path, firebase_project_id="p-proj1")                       # provider local (default)
    assert not a.firebase_enabled()


def test_identity_provider_firebase_enables_it_by_default(tmp_path):
    b, _ = _cfgobj(tmp_path, identity_provider="firebase", firebase_project_id="p-proj1")
    assert b.firebase_enabled() and not b.firebase_ready()                              # enabled, no web config yet


def test_legacy_firebase_web_config_key_is_a_fallback(tmp_path):
    a, repos = _cfgobj(tmp_path, identity_provider="firebase", firebase_project_id="p-proj1")
    repos.settings.set("firebase_web_config", WEB)
    assert a.firebase_ready() and a.public_config()["config"]["projectId"] == "p-proj1"
    repos.settings.set("firebase_web_config", WEB.replace("p-proj1.firebaseapp.com", "bad host;x"))
    assert not a.firebase_ready()                                                        # unvalidated legacy value refused
    repos.settings.set("firebase_web_config", WEB)
    a.update({"web_config": {"apiKey": "AIzaSyOTHER-123456", "authDomain": "p-proj1.firebaseapp.com",
                             "appId": "1:1:web:abc", "projectId": "p-proj1"}})
    assert a.public_config()["config"]["apiKey"] == "AIzaSyOTHER-123456"                 # saved settings win


def test_saved_settings_override_the_env_default(tmp_path):
    a, repos = _cfgobj(tmp_path, identity_provider="firebase", firebase_project_id="p-proj1")
    a.update({"signup_enabled": True})                       # other settings saved: firebase default still the env's
    assert a.firebase_enabled()
    a.update({"firebase_enabled": False})
    assert not a.firebase_enabled()
