import re
from urllib.parse import quote

import pytest

from e2e_helpers import DeviceClient

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "frame-ancestors 'none'")
AUTH_PAGES = ["/", "/conversation/" + quote("+61412345678"), "/devices", "/devices/pair",
              "/webhooks", "/tokens", "/account/security"]
ADMIN_PAGES = ["/admin/accounts", "/admin/fcm", "/admin/firebase-guide", "/admin/email", "/admin/users"]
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


@pytest.mark.parametrize("path", AUTH_PAGES + ADMIN_PAGES)
def test_pages_require_login(env, path):
    app, _, _ = env
    r = app.test_client().get(path)
    assert r.status_code == 302 and r.headers["Location"].startswith("/login")


def test_all_pages_render_clean_with_security_headers(env):
    app, c, _ = env
    for path in AUTH_PAGES + ADMIN_PAGES:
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
    assert app.test_client().get("/signup").status_code == 404


def test_api_json_is_no_store_with_security_headers(env):
    _, c, _ = env
    r = c.get("/api/v1/devices")
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Content-Security-Policy"] == CSP


def test_static_assets_served_and_vendored_qr_with_license(env):
    _, c, _ = env
    for f in ("app.js", "api.js", "threadmerge.js", "app.css", "sanitize.js", "vendor/qrcode.js", "vendor/qrcode-generator.LICENSE"):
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


def test_compose_posts_job_and_shows_pending(env, clock):
    app, c, csrf = env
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
    app, _, _ = env
    import smsgw.api.web as web
    ns = app.extensions["smsgw"]
    html = app.test_client().get("/login").get_data(as_text=True)
    assert "data-firebase" not in html
    # provider=firebase but no web config -> still local login
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)
    object.__setattr__(app.extensions["smsgw"].services.settings, "identity_provider", "firebase")
    html = app.test_client().get("/login").get_data(as_text=True)
    assert "data-firebase-config" not in html
    ns.repos.settings.set("firebase_web_config", '{"apiKey":"k","projectId":"p"}')
    html = app.test_client().get("/login").get_data(as_text=True)
    assert "data-firebase-config" in html and "vendor/firebase" in html
    assert 'name="password"' in html     # local login stays available


def test_signup_redirects_when_already_signed_in(env):
    _, c, _ = env
    r = c.get("/signup")
    assert r.status_code == 302 and r.headers["Location"] == "/"
