import dataclasses

from .conftest import build_app

PW = "password123"


def csrf(client):
    return {"X-CSRF-Token": client.get("/api/v1/auth/csrf").get_json()["csrf_token"]}


def setup_admin(client, name="root"):
    return client.post("/setup", json={"username": name, "password": PW})


def login(client, name, pw=PW):
    r = client.post("/api/v1/auth/login", json={"username": name, "password": pw})
    assert r.status_code == 200, r.get_data()
    return r.get_json()["csrf_token"]


def test_first_signup_via_setup_is_admin(client, services):
    r = setup_admin(client)
    assert r.status_code == 201
    a = services.repos.accounts.by_username("root")
    assert a.role == "admin" and a.status == "active"
    assert setup_admin(client, "second").status_code == 404
    assert services.repos.accounts.count() == 1


def test_signup_before_setup_rejected_then_setup_still_works(client, services):
    r = client.post("/api/v1/auth/signup", json={"username": "early", "email": "early@example.com", "password": PW})
    assert r.status_code == 409 and r.get_json()["error"] == "setup_required"
    assert services.repos.accounts.count() == 0
    assert setup_admin(client).status_code == 201


def test_setup_username_conflict_is_409_and_retryable(client, services):
    services.repos.accounts.create("root", status="pending", now=1)
    assert setup_admin(client).status_code == 409
    assert setup_admin(client, "other").status_code == 201


def test_cannot_reject_self_as_last_admin(app):
    c = app.test_client()
    setup_admin(c)
    h = {"X-CSRF-Token": login(c, "root")}
    me = c.get("/api/v1/admin/accounts").get_json()["accounts"][0]["id"]
    assert c.post(f"/api/v1/admin/accounts/{me}/reject", headers=h).status_code == 409


def test_json_errors_and_signup_flag_off_makes_active(make_services, settings):
    import dataclasses
    c = build_app(make_services(dataclasses.replace(settings, signup_requires_approval=False))).test_client()
    setup_admin(c)
    assert c.get("/api/v1/auth/login").status_code == 405
    assert c.get("/api/v1/auth/login").is_json
    r = c.post("/api/v1/auth/signup", json={"username": "u", "email": "u@example.com", "password": PW})
    assert r.get_json()["status"] == "active"
    assert c.post("/api/v1/auth/login", json={"username": " u ", "password": PW}).status_code == 200


def test_signup_disabled_returns_403(make_services, no_signup_settings):
    c = build_app(make_services(no_signup_settings)).test_client()
    r = c.post("/api/v1/auth/signup", json={"username": "x", "email": "x@example.com", "password": PW})
    assert r.status_code == 403


def test_signup_creates_pending_and_login_refused(client):
    setup_admin(client)
    r = client.post("/api/v1/auth/signup", json={"username": "bob", "email": "bob@example.com", "password": PW})
    assert r.status_code == 201 and r.get_json()["status"] == "pending"
    assert client.post("/api/v1/auth/signup", json={"username": "bob", "email": "bob@example.com", "password": PW}).status_code == 409
    assert client.post("/api/v1/auth/signup", json={"username": "z", "email": "z@example.com", "password": "short"}).status_code == 400
    assert client.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 401


def test_admin_approve_flow_and_non_admin_403(app, services):
    admin = app.test_client()
    setup_admin(admin)
    anon = app.test_client()
    anon.post("/api/v1/auth/signup", json={"username": "bob", "email": "bob@example.com", "password": PW})
    bob = {"id": services.repos.accounts.by_username("bob").id}
    assert anon.get("/api/v1/admin/accounts?status=pending").status_code == 401

    h = {"X-CSRF-Token": login(admin, "root")}
    lst = admin.get("/api/v1/admin/accounts?status=pending").get_json()["accounts"]
    assert [a["username"] for a in lst] == ["bob"]
    assert "password_hash" not in lst[0]
    assert admin.post(f"/api/v1/admin/accounts/{bob['id']}/approve", headers=h).status_code == 200
    assert services.repos.accounts.get(bob["id"]).status == "active"

    # non-admin cannot use admin endpoints
    user = app.test_client()
    uh = {"X-CSRF-Token": login(user, "bob")}
    assert user.get("/api/v1/admin/accounts").status_code == 403
    assert user.post(f"/api/v1/admin/accounts/{bob['id']}/approve", headers=uh).status_code == 403


def test_reject(app, services):
    admin = app.test_client()
    setup_admin(admin)
    app.test_client().post("/api/v1/auth/signup", json={"username": "bob", "email": "bob@example.com", "password": PW})
    bob = {"id": services.repos.accounts.by_username("bob").id}
    h = {"X-CSRF-Token": login(admin, "root")}
    assert admin.post(f"/api/v1/admin/accounts/{bob['id']}/reject", headers=h).status_code == 200
    assert services.repos.accounts.get(bob["id"]).status == "rejected"
    assert app.test_client().post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 401
    assert admin.post("/api/v1/admin/accounts/nope/approve", headers=h).status_code == 404


def test_csrf_required_on_cookie_session(app, services):
    admin = app.test_client()
    setup_admin(admin)
    app.test_client().post("/api/v1/auth/signup", json={"username": "bob", "email": "bob@example.com", "password": PW})
    bob = {"id": services.repos.accounts.by_username("bob").id}
    token = login(admin, "root")
    url = f"/api/v1/admin/accounts/{bob['id']}/approve"
    assert admin.post(url).status_code == 403
    assert admin.post(url, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert services.repos.accounts.get(bob["id"]).status == "pending"
    assert admin.post(url, headers={"X-CSRF-Token": token}).status_code == 200
    assert admin.get("/api/v1/auth/csrf").get_json()["csrf_token"] == token


def test_bearer_token_exempt_from_csrf_but_not_admin(app, services):
    admin = app.test_client()
    setup_admin(admin)
    root = services.repos.accounts.by_username("root")
    raw = services.tokens.issue_token(root.id, {"read"}, None, "t")
    c = app.test_client()
    # bearer-authenticated logout-style state change passes CSRF gate
    r = c.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 200
    # but API tokens never grant admin endpoints
    r = c.get("/api/v1/admin/accounts", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 401
    assert c.get("/api/v1/admin/accounts", headers={"Authorization": "Bearer smsgw_bad"}).status_code == 401


def test_session_cookie_flags(app):
    c = app.test_client()
    setup_admin(c)
    r = c.post("/api/v1/auth/login", json={"username": "root", "password": PW})
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" in cookie


def test_logout_clears_session(app):
    c = app.test_client()
    setup_admin(c)
    h = {"X-CSRF-Token": login(c, "root")}
    assert c.post("/api/v1/auth/logout", headers=h).status_code == 200
    assert c.get("/api/v1/admin/accounts").status_code == 401


def test_login_firebase_when_configured(make_services, settings):
    import dataclasses
    fb_services = make_services(dataclasses.replace(settings, identity_provider="firebase"), firebase_project_id="p",
                                firebase_verifier=lambda t, r, audience: {"aud": audience, "user_id": "u7"})
    c = build_app(fb_services).test_client()
    assert c.post("/api/v1/auth/login", json={"id_token": "tok"}).status_code == 409    # no admin yet: /setup first
    assert fb_services.repos.accounts.by_external_id("u7") is None                      # Google never makes the first account
    fb_services.repos.accounts.create("root", role="admin", status="active", now=1)
    r = c.post("/api/v1/auth/login", json={"id_token": "tok"})
    assert r.status_code == 403 and r.get_json()["error"] == "pending_approval"
    acct = fb_services.repos.accounts.by_external_id("u7")
    fb_services.repos.accounts.set_status(acct.id, "active")
    r = c.post("/api/v1/auth/login", json={"id_token": "tok"})
    assert r.status_code == 200
    assert fb_services.repos.accounts.by_external_id("u7") is not None
    # not configured -> rejected
    s2 = make_services(settings)
    s2.repos.accounts.create("root2", role="admin", status="active", now=1)
    c2 = build_app(s2).test_client()
    assert c2.post("/api/v1/auth/login", json={"id_token": "tok"}).status_code == 401
