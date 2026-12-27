"""First-run gate: while no administrator exists, /setup is the only way in."""
import pytest

from e2e_helpers import make_app
from jobs.conftest import Clock

PW = "correct horse battery"
GATED_PAGES = ["/login", "/admin/login", "/signup", "/", "/devices", "/devices/pair", "/webhooks", "/tokens", "/conversation/%2B614",
               "/admin", "/admin/users", "/admin/settings", "/admin/fcm", "/admin/auth", "/admin/email",
               "/admin/audit", "/admin/accounts", "/account/security", "/invite/" + "a" * 30,
               "/verify-email/" + "a" * 30, "/totp/recover/" + "a" * 30, "/password-reset/" + "a" * 30,
               "/approve/" + "a" * 30]
GATED_POSTS = ["/api/v1/auth/login", "/api/v1/auth/login/firebase", "/api/v1/auth/login/totp",
               "/api/v1/auth/login/totp/email-recovery", "/api/v1/auth/signup", "/api/v1/auth/invite/accept",
               "/api/v1/auth/verify-email", "/api/v1/auth/totp/recover", "/api/v1/auth/password-reset/request",
               "/api/v1/auth/password-reset/complete", "/api/v1/account/approve", "/api/v1/account/approve/info"]


@pytest.fixture
def fresh(tmp_path):
    app, *_ = make_app(tmp_path, Clock(), settings={"signup_enabled": True})
    return app, app.test_client()


@pytest.mark.parametrize("path", GATED_PAGES)
def test_pages_redirect_to_setup_while_no_admin(fresh, path):
    _, c = fresh
    r = c.get(path)
    assert r.status_code == 302 and r.headers["Location"] == "/setup", path


@pytest.mark.parametrize("path", GATED_POSTS)
def test_gated_posts_return_setup_required(fresh, path):
    _, c = fresh
    r = c.post(path, json={"username": "a", "password": "b", "id_token": "t", "token": "t", "email": "a@b.co"})
    assert r.status_code == 409 and r.json == {"error": "setup_required"}, path


def test_open_endpoints_stay_reachable(fresh):
    _, c = fresh
    assert c.get("/healthz").status_code == 200
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/setup").status_code == 200
    assert c.get("/api/v1/auth/firebase-config").status_code == 200


def test_login_template_never_renders_form_without_admin(fresh):
    # even if the template were reached some other way (needs_setup=True), no credentials form or Google button
    app, _ = fresh
    with app.test_request_context("/login"):
        from flask import render_template
        html = render_template("login.html", account=None, is_admin=False, needs_setup=True, signup_enabled=True,
                               google=True)
    assert 'name="password"' not in html and "google-signin" not in html and "login-form" not in html
    assert "has not been set up yet" in html and 'href="/setup"' in html


def test_google_cannot_create_the_first_account(fresh):
    app, c = fresh
    ns = app.extensions["smsgw"]
    ns.services.firebase._verifier = lambda t, r, audience: {"aud": audience, "user_id": "g1"}
    cfg = {"apiKey": "AIzaSyDUMMYKEY-12345", "authDomain": "proj-x.firebaseapp.com", "appId": "1:1:web:a", "projectId": "proj-x"}
    ns.services.auth.update({"firebase_enabled": True, "project_id": "proj-x", "web_config": cfg, "signup_enabled": True,
                             "signup_requires_approval": False})
    assert c.post("/api/v1/auth/login/firebase", json={"id_token": "x"}).status_code == 409
    assert c.post("/api/v1/auth/login", json={"id_token": "x"}).status_code == 409
    assert ns.repos.accounts.count() == 0
    assert c.post("/setup", json={"username": "boss", "password": PW}).status_code == 201     # setup still works


def test_after_setup_the_gate_opens(fresh):
    app, c = fresh
    assert c.post("/setup", json={"username": "boss", "password": PW}).status_code == 201
    assert c.get("/setup").status_code == 404
    html = c.get("/login").get_data(as_text=True)
    assert c.get("/login").status_code == 200 and 'name="password"' in html and "has not been set up" not in html
    assert c.get("/signup").status_code == 200
    assert c.get("/devices").headers["Location"] == "/login"
    assert c.post("/api/v1/auth/login", json={"username": "boss", "password": PW}).status_code == 200
