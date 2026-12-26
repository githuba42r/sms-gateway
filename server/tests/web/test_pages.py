import re
from urllib.parse import quote

import pytest

from e2e_helpers import DeviceClient

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "frame-ancestors 'none'")
AUTH_PAGES = ["/", "/conversations", "/conversation/" + quote("+61412345678"), "/contacts", "/devices", "/devices/pair",
              "/webhooks", "/tokens", "/account/security"]
ADMIN_PAGES = ["/admin/settings", "/admin/fcm", "/admin/auth", "/admin/audit", "/admin/firebase-guide",
               "/admin/email", "/admin/users"]
ADMIN_REDIRECTS = ["/admin", "/admin/accounts"]      # -> /admin/users
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.I)
INLINE_STYLE = re.compile(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", re.I)
# external *resources* (scripts, styles, images, frames, form targets); plain <a> links out are allowed
# (the Firebase guide links to Google's consoles)
EXTERNAL = re.compile(r"""<(?:script|link|img|iframe|source|video|audio|form|embed|object)\b[^>]*\b(?:src|href|action|data)\s*=\s*["']?(?:https?:)?//""", re.I)


def _assert_clean(r):
    html = r.get_data(as_text=True)
    assert r.headers["Content-Security-Policy"] == CSP
    assert not INLINE_SCRIPT.search(html), "inline <script>"
    assert not INLINE_STYLE.search(html), "inline style / handler"
    assert not EXTERNAL.search(html), "external resource"


@pytest.mark.parametrize("path", AUTH_PAGES + ADMIN_PAGES + ADMIN_REDIRECTS)
def test_pages_require_login(env, path):
    app, _, _ = env
    r = app.test_client().get(path)
    assert r.status_code == 302 and r.headers["Location"].startswith("/login")


def test_all_pages_render_clean_with_security_headers(env, user_client):
    app, admin, _ = env
    uc, _ = user_client
    # task 23: an admin sees the admin console + own security page; a user sees the user pages (+ security)
    for c, paths in ((admin, ADMIN_PAGES + ["/account/security"]), (uc, AUTH_PAGES)):
      for path in paths:
        r = c.get(path)
        assert r.status_code == 200, path
        _assert_clean(r)
        assert r.headers["Cache-Control"] == "no-store"
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["Referrer-Policy"] == "no-referrer"
        assert "text/html" in r.headers["Content-Type"]
    for path in ("/login", "/signup"):
        r = app.test_client().get(path)
        assert r.status_code == 200, path
        _assert_clean(r)


def test_user_detail_page_renders_clean(env, user_client):
    app, admin, _ = env
    uc, _ = user_client
    for a in app.extensions["smsgw"].repos.accounts.list_all():
        r = admin.get(f"/admin/users/{a.id}")
        assert r.status_code == 200, a.username
        _assert_clean(r)
        assert r.headers["Cache-Control"] == "no-store"
    assert uc.get("/admin/users/" + "0" * 32).status_code in (302, 403)


def test_setup_page_only_before_first_admin(tmp_path, clock):
    from e2e_helpers import make_app
    app, *_ = make_app(tmp_path, clock)
    c = app.test_client()
    r = c.get("/setup")
    assert r.status_code == 200 and b"<form" in r.data
    _assert_clean(r)
    c.post("/setup", json={"username": "boss", "password": "correct horse battery"})
    assert c.get("/setup").status_code == 404


def test_signup_page_404_when_disabled(tmp_path, clock):
    from e2e_helpers import make_app
    app, *_ = make_app(tmp_path, clock, settings={"signup_enabled": False})
    c = app.test_client()
    assert c.get("/signup").headers["Location"] == "/setup"      # no administrator yet: /setup comes first
    c.post("/setup", json={"username": "boss", "password": "correct horse battery"})
    assert c.get("/signup").status_code == 404


def test_api_json_is_no_store_with_security_headers(env):
    _, c, _ = env
    r = c.get("/api/v1/devices")
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Content-Security-Policy"] == CSP


def test_static_assets_served_and_vendored_qr_with_license(env):
    _, c, _ = env
    for f in ("app.js", "api.js", "threadmodel.js", "app.css", "sanitize.js", "vendor/qrcode.js", "vendor/qrcode-generator.LICENSE"):
        r = c.get("/static/" + f)
        assert r.status_code == 200, f
    assert b"Kazuhiko Arase" in c.get("/static/vendor/qrcode-generator.LICENSE").data


@pytest.mark.parametrize("path", ADMIN_PAGES)
def test_admin_pages_forbidden_for_users(env, user_client, path):
    c, _ = user_client
    assert c.get(path).status_code == 403


def test_admin_nav_hidden_from_users(env, user_client):
    c, _ = user_client
    html = c.get("/").get_data(as_text=True)
    assert "/admin/fcm" not in html and "/admin/accounts" not in html
    assert "/devices" in html


def test_compose_posts_job_and_shows_pending(env, user_client, clock):
    c, csrf = user_client
    qr = c.post("/api/v1/devices/pair", headers=csrf).json
    import json
    dev = DeviceClient(c, clock)
    assert dev.register(json.loads(qr["payload_json"])["token"]).status_code == 201
    assert c.put("/api/v1/account/default-device", json={"device_id": dev.device_id},
                 headers=csrf).status_code == 200
    # the compose box posts exactly this contract
    r = c.post("/api/v1/messages", headers=csrf,
               json={"to": "+61412345678", "text": "hi there", "device_id": dev.device_id, "sim": None})
    assert r.status_code == 202
    job = r.json["jobs"][0]
    assert job["state"] == "queued"
    assert c.get(f"/api/v1/messages/{job['id']}").json["state"] == "queued"   # polled by the thread view
    page = c.get("/conversation/" + quote("+61412345678")).get_data(as_text=True)
    assert 'data-number="+61412345678"' in page
    assert "hi there" not in page          # bodies only ever arrive via JSON and textContent


def test_csrf_required_for_page_driven_writes(env):
    _, c, _ = env
    assert c.post("/api/v1/tokens", json={"label": "x", "scopes": ["read"]}).status_code == 403


def test_firebase_login_only_when_configured(env, monkeypatch):
    app, admin, csrf = env
    import smsgw.api.web as web
    html = app.test_client().get("/login").get_data(as_text=True)
    assert "google-signin" not in html
    # enabled in the settings but the SDK is not vendored -> still local login only
    cfg = {"apiKey": "AIzaSyDUMMYKEY-12345", "authDomain": "p-proj1.firebaseapp.com", "appId": "1:123456:web:abcdef",
           "projectId": "p-proj1"}
    r = admin.put("/api/v1/admin/auth", headers=csrf, json={"firebase_enabled": True, "project_id": "p-proj1",
                                                              "web_config": cfg})
    assert r.status_code == 200
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: False)
    assert "google-signin" not in app.test_client().get("/login").get_data(as_text=True)
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)
    html = app.test_client().get("/login").get_data(as_text=True)
    assert 'id="google-signin"' in html and "vendor/firebase/firebase-auth.bundle.js" in html
    assert 'name="password"' in html     # local login stays available
    # config fetch + SDK init happen on page load (googlelogin.js is loaded before login.js), not in the click handler
    assert html.index("googlelogin.js") < html.index("/static/login.js")


def test_login_js_does_not_fetch_config_in_the_click_handler():
    from pathlib import Path
    st = Path(__file__).parents[2] / "smsgw" / "web" / "static"
    assert "firebase-config" not in (st / "login.js").read_text()
    g = (st / "googlelogin.js").read_text()
    assert "firebase-config" in g and "env.sdk.signIn()" in g
    entry = (Path(__file__).parents[2] / "tools" / "firebase_entry.js").read_text()
    assert "SGFirebase" in entry and "signInWithPopup" in entry and "init:" in entry


def test_signup_redirects_when_already_signed_in(env):
    _, c, _ = env
    r = c.get("/signup")
    assert r.status_code == 302 and r.headers["Location"] == "/"


def test_every_page_shows_the_server_version_next_to_the_brand(env, user_client):
    app, admin, _ = env
    uc, _ = user_client
    version = app.jinja_env.globals["app_version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    for c, paths in ((admin, ["/admin/settings"]), (uc, ["/", "/devices"])):
        for path in paths:
            html = c.get(path).get_data(as_text=True)
            assert f'id="app-version" title="Server version">v{version}</span>' in html, path
    assert f">v{version}</span>" in app.test_client().get("/login").get_data(as_text=True)
