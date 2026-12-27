"""Google account linking and "Google sign-in required" (docs/superpowers/specs/2026-12-26-google-account-linking-design.md):
the /api/v1/account/google routes, one owner per Google uid server-wide, the login / signup / invitation policy, the admin
setting and views, the login, admin-login and link pages."""
import pytest

from e2e_helpers import USER_PW
from smsgw.api import web

CFG = {"apiKey": "AIzaSyDUMMYKEY-12345", "authDomain": "proj-x.firebaseapp.com", "appId": "1:123456:web:abcdef",
       "projectId": "proj-x"}
TOKENS = {                                         # fake ID token -> Google claims (never a real Firebase id)
    "g-alice": {"user_id": "uid-alice", "email": "alice.g@gmail.com", "email_verified": True},
    "g-alice2": {"user_id": "uid-alice2", "email": "alice.two@gmail.com", "email_verified": True},
    "g-boss": {"user_id": "uid-boss", "email": "boss.g@gmail.com", "email_verified": True},
    "g-unverified": {"user_id": "uid-unv", "email": "x@gmail.com", "email_verified": False},
}


@pytest.fixture
def g(env, monkeypatch):
    """Google sign-in enabled and configured (the SDK counts as vendored); returns env."""
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)

    def verifier(token, request, audience):
        if token not in TOKENS:
            raise ValueError("bad token")
        return {"aud": audience, **TOKENS[token]}
    env.ns.services.firebase._verifier = verifier
    r = env.admin.put("/api/v1/admin/auth", headers=env.acsrf,
                      json={"firebase_enabled": True, "project_id": "proj-x", "web_config": CFG})
    assert r.status_code == 200, r.json
    return env


def link(c, h, token):
    return c.post("/api/v1/account/google", headers=h, json={"id_token": token})


def require(env, on=True):
    return env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json={"google_required": on})


def login(c, username, password=USER_PW):
    return c.post("/api/v1/auth/login", json={"username": username, "password": password})


# ---------------- the routes ----------------
def test_list_link_and_unlink(g):
    c, h = g.user("alice", email="alice@example.com")
    r = c.get("/api/v1/account/google")
    assert r.status_code == 200 and r.json == {"links": [], "limit": 5, "enabled": True, "required": False}
    r = link(c, h, "g-alice")
    assert r.status_code == 201 and r.json["email"] == "alice.g@gmail.com" and r.json["via"] == "profile"
    assert r.json["last_used_ts"] is None
    lid = r.json["id"]
    (row,) = g.ns.repos.google_links.list_for_account(g.account("alice").id)
    assert row.uid == "uid-alice" and b"alice.g" not in row.email_enc          # the email is stored encrypted
    assert c.get("/api/v1/account/google").json["links"][0]["email"] == "alice.g@gmail.com"
    audit = g.ns.services.audit.list(action="google.linked")
    assert [e["detail"] for e in audit] == ["via=profile"] and "gmail" not in str(audit)
    assert c.delete(f"/api/v1/account/google/{lid}", headers=h).json == {"ok": True}   # alice has a password
    assert c.get("/api/v1/account/google").json["links"] == []
    assert g.ns.services.audit.list(action="google.unlinked")
    assert c.delete(f"/api/v1/account/google/{lid}", headers=h).status_code == 404


def test_link_errors(g):
    c, h = g.user("alice")
    assert link(c, h, "nope").status_code == 400 and link(c, h, "nope").json["error"] == "invalid_id_token"
    r = link(c, h, "g-unverified")
    assert r.status_code == 403 and r.json["error"] == "google_email_unverified"
    assert link(c, h, "g-alice").status_code == 201
    r = link(c, h, "g-alice")                                                  # again, own account
    assert r.status_code == 409 and r.json == {"error": "google_already_linked"}
    for i in range(4):
        TOKENS[f"g-extra{i}"] = {"user_id": f"uid-extra{i}", "email": f"e{i}@gmail.com", "email_verified": True}
        assert link(c, h, f"g-extra{i}").status_code == 201
    TOKENS["g-sixth"] = {"user_id": "uid-sixth", "email": "six@gmail.com", "email_verified": True}
    r = link(c, h, "g-sixth")
    assert r.status_code == 409 and r.json == {"error": "google_link_limit", "limit": 5}
    g.admin.put("/api/v1/admin/auth", headers=g.acsrf, json={"firebase_enabled": False})
    r = link(c, h, "g-sixth")
    assert r.status_code == 404 and r.json["error"] == "google_disabled"


def test_session_and_csrf_required(g):
    c, h = g.user("alice")
    assert c.post("/api/v1/account/google", json={"id_token": "g-alice"}).status_code == 403          # no CSRF token
    assert g.app.test_client().get("/api/v1/account/google").status_code == 401
    tok = c.post("/api/v1/tokens", headers=h, json={"scopes": ["read"]}).json["token"]
    bearer = {"Authorization": f"Bearer {tok}"}
    assert g.app.test_client().get("/api/v1/account/google", headers=bearer).status_code == 401      # session only


@pytest.mark.parametrize("first, second", [("user", "admin"), ("admin", "user")])
def test_a_google_account_belongs_to_one_account_server_wide(g, first, second):
    """The uid of a Google account linked anywhere (user or administrator) cannot be linked to another account: the one generic
    409, nothing about which account holds it; signing in with it always lands on its one owner."""
    cu, hu = g.user("alice")
    parties = {"user": (cu, hu, g.account("alice").id), "admin": (g.admin, g.acsrf, g.account("boss").id)}
    c1, h1, owner = parties[first]
    c2, h2, _ = parties[second]
    assert link(c1, h1, "g-alice").status_code == 201
    r = link(c2, h2, "g-alice")
    assert r.status_code == 409 and r.json == {"error": "google_already_linked"}
    assert "alice" not in r.get_data(as_text=True).replace("google_already_linked", "") and "boss" not in r.get_data(as_text=True)
    assert [x.account_id for x in g.ns.repos.google_links.list_all()] == [owner]
    r = g.app.test_client().post("/api/v1/auth/login/firebase", json={"id_token": "g-alice"})
    assert r.status_code == 200 and r.json["account"]["id"] == owner
    assert g.ns.repos.google_links.by_uid("uid-alice").last_used_ts is not None    # each Google sign-in records its use


def test_unlink_guards_the_last_way_in(g):
    gc = g.app.test_client()
    TOKENS["g-gonly"] = {"user_id": "uid-gonly", "email": "gonly@gmail.com", "email_verified": True}
    g.admin.put("/api/v1/admin/auth", headers=g.acsrf, json={"signup_enabled": True, "signup_requires_approval": False})
    r = gc.post("/api/v1/auth/login/firebase", json={"id_token": "g-gonly"})             # Google signup: no password
    assert r.status_code == 200
    h = {"X-CSRF-Token": r.json["csrf_token"]}
    assert [e["detail"] for e in g.ns.services.audit.list(action="google.linked")] == ["via=signup"]
    (only,) = gc.get("/api/v1/account/google").json["links"]
    assert only["via"] == "signup" and only["email"] == "gonly@gmail.com" and only["last_used_ts"]
    r = gc.delete(f"/api/v1/account/google/{only['id']}", headers=h)
    assert r.status_code == 409 and r.json["error"] == "last_sign_in_method"
    assert link(gc, h, "g-alice2").status_code == 201
    assert gc.delete(f"/api/v1/account/google/{only['id']}", headers=h).status_code == 200   # another link remains
    # a user WITH a password, while Google sign-in is required: the last link stays (else the password would sign in again)
    c, hu = g.user("alice", email="alice@example.com")
    lid = link(c, hu, "g-alice").json["id"]
    assert require(g).status_code == 200
    assert c.delete(f"/api/v1/account/google/{lid}", headers=hu).json["error"] == "last_sign_in_method"
    blid = link(g.admin, g.acsrf, "g-boss").json["id"]
    assert g.admin.delete(f"/api/v1/account/google/{blid}", headers=g.acsrf).json["error"] == "needs_credentials"   # no email yet
    g.ns.repos.accounts.set_email(g.account("boss").id, "boss@example.com", verified=True)
    assert g.admin.delete(f"/api/v1/account/google/{blid}", headers=g.acsrf).status_code == 200   # administrators keep the password


def test_another_accounts_link_is_not_found(g):
    c, h = g.user("alice")
    lid = link(c, h, "g-alice").json["id"]
    other, ho = g.user("bob")
    assert other.delete(f"/api/v1/account/google/{lid}", headers=ho).status_code == 404
    assert g.ns.repos.google_links.get(lid) is not None


# ---------------- "Google sign-in required" ----------------
def test_required_needs_google_ready_and_locks_google_on(env, monkeypatch):
    r = require(env)
    assert r.status_code == 422 and r.json["error"] == "google_not_ready"
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: False)
    env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json={"firebase_enabled": True, "project_id": "proj-x", "web_config": CFG})
    assert require(env).json["error"] == "google_not_ready"                          # SDK not vendored
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)
    r = require(env)
    assert r.status_code == 200 and r.json["google_required"] is True
    assert "fields=google_required" in [e["detail"] for e in env.ns.services.audit.list(action="settings.auth.update")]
    for body in ({"firebase_enabled": False}, {"web_config": None}, {"project_id": None}):
        r = env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json=body)
        assert r.status_code == 422 and r.json["error"] in ("google_required_on", "firebase_not_configured"), body
    assert env.ns.services.auth.google_required() is True                           # nothing changed
    r = env.admin.put("/api/v1/admin/auth", headers=env.acsrf, json={"google_required": False, "firebase_enabled": False})
    assert r.status_code == 200 and r.json["google_required"] is False and r.json["firebase_enabled"] is False


def test_login_policy_linked_grandfathered_admin(g):
    ca, ha = g.user("alice")
    link(ca, ha, "g-alice")
    g.user("carol")                                                                  # no Google link: grandfathered
    link(g.admin, g.acsrf, "g-boss")
    assert require(g).status_code == 200
    anon = g.app.test_client()
    r = login(anon, "alice")
    assert r.status_code == 403 and r.json["error"] == "google_required" and "csrf_token" not in r.json
    assert login(anon, "alice", "wrong password!").json == {"error": "invalid credentials"}       # no oracle
    assert login(anon, "nobody").json == {"error": "invalid credentials"}
    assert login(anon, "carol").status_code == 200
    assert login(g.app.test_client(), "boss").status_code == 200                     # administrator, linked or not
    assert g.app.test_client().post("/api/v1/auth/login/firebase", json={"id_token": "g-alice"}).status_code == 200
    assert g.app.test_client().get("/api/v1/account/google").status_code == 401


def test_local_login_answer_suggests_linking_only_without_a_link(g):
    c, h = g.user("alice")
    assert login(g.app.test_client(), "alice").json.get("link_google") is True
    link(c, h, "g-alice")
    assert "link_google" not in login(g.app.test_client(), "alice").json
    g.admin.put("/api/v1/admin/auth", headers=g.acsrf, json={"firebase_enabled": False})
    g.user("bob")
    assert "link_google" not in login(g.app.test_client(), "bob").json


def test_signup_refused_under_the_policy(g):
    g.admin.put("/api/v1/admin/auth", headers=g.acsrf, json={"signup_enabled": True})
    anon = g.app.test_client()
    assert anon.get("/signup").status_code == 200
    require(g)
    r = anon.post("/api/v1/auth/signup", json={"username": "dan", "password": USER_PW, "email": "d@example.com"})
    assert r.status_code == 403 and r.json["error"] == "google_required"
    assert anon.get("/signup").headers["Location"].endswith("/login")
    assert 'href="/signup"' not in anon.get("/login").get_data(as_text=True)
    TOKENS["g-new"] = {"user_id": "uid-new", "email": "new@gmail.com", "email_verified": True}
    assert anon.post("/api/v1/auth/login/firebase", json={"id_token": "g-new"}).status_code in (200, 403)   # signup policy


def _invite(env, role):
    r = env.admin.post("/api/v1/admin/users", headers=env.acsrf, json={"username": f"inv-{role}", "email": f"{role}@example.com",
                                                                       "role": role})
    return r.json["invite_link"].rsplit("/", 1)[1]


def test_invitations_under_the_policy(g):
    user_tok, admin_tok = _invite(g, "user"), _invite(g, "admin")
    require(g)
    anon = g.app.test_client()
    page = anon.get(f"/invite/{user_tok}").get_data(as_text=True)
    assert "requires Google sign-in" in page and 'id="invite-password-box" hidden' in page
    r = anon.post("/api/v1/auth/invite/accept", json={"token": user_tok, "password": USER_PW})
    assert r.status_code == 403 and r.json["error"] == "google_required"
    assert g.account("inv-user").status == "invited"                                  # nothing consumed
    assert anon.post("/api/v1/auth/invite/claim", json={"token": user_tok}).status_code == 200
    r = anon.post("/api/v1/auth/login/firebase", json={"id_token": "g-alice"})
    assert r.status_code == 200 and r.json["account"]["username"] == "inv-user"
    (row,) = g.ns.repos.google_links.list_for_account(g.account("inv-user").id)
    assert row.via == "invitation" and g.ns.services.links.email(row) == "alice.g@gmail.com"
    r = g.app.test_client().post("/api/v1/auth/invite/accept", json={"token": admin_tok, "password": USER_PW})
    assert r.status_code == 200 and r.json["account"]["role"] == "admin"            # administrators keep the password


# ---------------- admin views: whether, how many and which ----------------
def test_admin_sees_links_with_emails(g):
    c, h = g.user("alice")
    link(c, h, "g-alice")
    link(c, h, "g-alice2")
    users = {u["username"]: u for u in g.admin.get("/api/v1/admin/users").json["users"]}
    assert users["alice"]["google_linked"] is True and users["alice"]["google_links"] == 2 and users["alice"]["type"] == "cloud"
    assert users["boss"]["google_linked"] is False and users["boss"]["type"] == "local"
    d = g.admin.get(f"/api/v1/admin/users/{g.account('alice').id}").json
    assert sorted(x["email"] for x in d["google_accounts"]) == ["alice.g@gmail.com", "alice.two@gmail.com"]
    assert {"via", "linked_ts", "last_used_ts", "id"} <= set(d["google_accounts"][0])


# ---------------- pages ----------------
def test_login_page_leads_with_google_and_hides_the_password_form(env, g):
    html = g.app.test_client().get("/login").get_data(as_text=True)
    assert html.index('id="google-signin"') < html.index('id="login-form"')
    assert '<form id="login-form" autocomplete="on" hidden>' in html and 'id="password-reveal"' in html
    assert 'href="/admin/login"' in html


def test_login_page_unchanged_without_google(env):
    html = env.app.test_client().get("/login").get_data(as_text=True)
    assert '<form id="login-form" autocomplete="on">' in html and "google-signin" not in html and "password-reveal" not in html


def test_admin_login_page_is_password_only_and_always_there(g):
    require(g)
    r = g.app.test_client().get("/admin/login")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Administrator sign-in" in html and '<form id="login-form" autocomplete="on">' in html
    assert "google-signin" not in html and "firebase-auth.bundle.js" not in html and 'href="/signup"' not in html
    assert g.admin.get("/admin/login").headers["Location"].endswith("/admin/users")      # signed in already


def test_link_page_needs_a_session_and_google(g):
    anon = g.app.test_client()
    assert "Link a Google account" not in anon.get("/login?link=google").get_data(as_text=True)    # plain login page
    c, _ = g.user("alice")
    r = c.get("/login?link=google")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Link a Google account" in html and 'data-page="google-link"' in html
    assert "googlelink.js" in html and "googlelogin.js" in html
    g.admin.put("/api/v1/admin/auth", headers=g.acsrf, json={"firebase_enabled": False})
    assert c.get("/login?link=google").headers["Location"].endswith("/account/security#google-accounts")
    assert c.get("/login").status_code == 302


def test_security_page_has_the_google_card_for_every_account(g):
    c, _ = g.user("alice")
    html = c.get("/account/security").get_data(as_text=True)
    assert 'id="google-accounts"' in html and 'data-has-password="1"' in html and "googleaccounts.js" in html
    assert 'id="google-reset-panel"' in html
    assert 'id="google-accounts"' in g.admin.get("/account/security").get_data(as_text=True)
