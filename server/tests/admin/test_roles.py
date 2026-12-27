"""Role separation: admin = server management only, user = devices/keys/webhooks/messages only."""
import re

import pytest

# Every rule of the app must be listed here with exactly one class. A new route fails
# test_route_classification_is_exhaustive until someone classifies it (and thus decides who may use it).
#   public  = reachable without a session (credentials in the body / link token / device signature)
#   device  = authenticated by the phone's signature, never by a browser session
#   shared  = any signed-in account (login state, own password/2FA)
#   admin   = administrators only (403 for users)
#   user    = users only (403 admin_cannot_use_user_features for administrators)
ROUTES = {
    # ---- public ----
    ("GET", "/healthz"): "public", ("GET", "/login"): "public", ("GET", "/admin/login"): "public", ("GET", "/setup"): "public",
    ("POST", "/setup"): "public", ("GET", "/signup"): "public", ("GET", "/invite/<token>"): "public",
    ("GET", "/totp/recover/<token>"): "public", ("GET", "/verify-email/<token>"): "public",
    ("POST", "/api/v1/auth/login"): "public", ("POST", "/api/v1/auth/login/firebase"): "public",
    ("GET", "/api/v1/auth/firebase-config"): "public",
    ("POST", "/api/v1/auth/login/totp"): "public", ("POST", "/api/v1/auth/login/totp/email-recovery"): "public",
    ("POST", "/api/v1/auth/signup"): "public", ("POST", "/api/v1/auth/invite/accept"): "public",
    ("POST", "/api/v1/auth/invite/claim"): "public", ("DELETE", "/api/v1/auth/invite/claim"): "public",
    ("POST", "/api/v1/auth/verify-email"): "public", ("POST", "/api/v1/auth/totp/recover"): "public",
    ("GET", "/password-reset/<token>"): "public", ("POST", "/api/v1/auth/password-reset/request"): "public",
    ("POST", "/api/v1/auth/password-reset/complete"): "public",
    # a user's own change approved by the emailed link (ownchanges.py): the link is the proof (no session)
    ("GET", "/approve/<token>"): "public", ("POST", "/api/v1/account/approve"): "public",
    ("POST", "/api/v1/account/approve/info"): "public",
    ("GET", "/static/<path:filename>"): "public", ("GET", "/pair"): "public",
    # phone sign-in (spec docs/superpowers/specs/2026-12-25-phone-auth-design.md §3.1): the poll secret is the credential
    ("GET", "/api/v1/auth/methods"): "public", ("POST", "/api/v1/auth/phone/start"): "public",
    ("GET", "/api/v1/auth/phone/<request_id>/status"): "public", ("POST", "/api/v1/auth/phone/<request_id>/resend"): "public",
    ("POST", "/api/v1/auth/phone/<request_id>/cancel"): "public",
    ("POST", "/api/v1/auth/phone/<request_id>/complete"): "public",
    # extension OAuth: the token endpoint is public (code + PKCE + key proof)
    ("POST", "/oauth/token"): "public",
    # the extension's phone grant (spec §9.1): the phone sign-in with client kind oauth; the poll secret is the credential
    ("POST", "/oauth/phone/start"): "public", ("GET", "/oauth/phone/<request_id>/status"): "public",
    ("POST", "/oauth/phone/<request_id>/cancel"): "public", ("POST", "/oauth/phone/<request_id>/complete"): "public",
    # ---- device (signature auth) ----
    ("POST", "/api/v1/device/register"): "public", ("GET", "/api/v1/device/bootstrap"): "public",
    ("PUT", "/api/v1/device/fcm-token"): "device",
    ("POST", "/api/v1/device/heartbeat"): "device", ("POST", "/api/v1/device/jobs/pull"): "device",
    ("POST", "/api/v1/device/jobs/<job_id>/report"): "device", ("POST", "/api/v1/device/messages"): "device",
    ("GET", "/api/v1/device/sync-cursor"): "device", ("GET", "/api/v1/device/account"): "device", ("POST", "/api/v1/device/contacts"): "device",
    ("GET", "/api/v1/device/jobs/<job_id>/attachments/<attachment_id>"): "device",
    ("PUT", "/api/v1/device/messages/<device_msg_id>/parts/<int:ordinal>"): "device",
    ("PUT", "/api/v1/device/messages/<device_msg_id>/parts/<int:ordinal>/missing"): "device",
    ("GET", "/api/v1/device/auth/pending"): "device", ("GET", "/api/v1/device/auth/<request_id>"): "device",
    ("POST", "/api/v1/device/auth/<request_id>/decision"): "device",
    # ---- shared ----
    ("GET", "/account/security"): "shared", ("POST", "/api/v1/auth/logout"): "shared",
    ("GET", "/api/v1/auth/csrf"): "shared", ("GET", "/api/v1/account/security"): "shared",
    ("POST", "/api/v1/account/totp/begin"): "shared", ("POST", "/api/v1/account/totp/confirm"): "shared",
    ("POST", "/api/v1/account/totp/disable"): "shared", ("POST", "/api/v1/account/totp/recovery-codes"): "shared",
    ("GET", "/api/v1/account/email"): "shared", ("POST", "/api/v1/account/email"): "shared",
    ("POST", "/api/v1/account/password"): "shared", ("POST", "/api/v1/account/password/remove"): "shared", ("POST", "/api/v1/account/sessions/revoke"): "shared",
    ("GET", "/api/v1/account/google"): "shared", ("POST", "/api/v1/account/google"): "shared",
    ("DELETE", "/api/v1/account/google/<link_id>"): "shared", ("PUT", "/api/v1/account/profile"): "shared",
    # ---- admin ----
    ("GET", "/admin"): "admin", ("GET", "/admin/users"): "admin", ("GET", "/admin/users/<account_id>"): "admin",
    ("GET", "/admin/accounts"): "admin", ("GET", "/admin/settings"): "admin", ("GET", "/admin/fcm"): "admin",
    ("GET", "/admin/auth"): "admin", ("GET", "/admin/email"): "admin", ("GET", "/admin/audit"): "admin",
    ("GET", "/admin/firebase-guide"): "admin",
    ("GET", "/api/v1/admin/overview"): "admin",
    ("GET", "/api/v1/admin/accounts"): "admin", ("POST", "/api/v1/admin/accounts/<account_id>/approve"): "admin",
    ("POST", "/api/v1/admin/accounts/<account_id>/reject"): "admin",
    ("GET", "/api/v1/admin/users"): "admin", ("POST", "/api/v1/admin/users"): "admin",
    ("GET", "/api/v1/admin/users/<account_id>"): "admin", ("DELETE", "/api/v1/admin/users/<account_id>"): "admin",
    ("POST", "/api/v1/admin/users/<account_id>/block"): "admin",
    ("POST", "/api/v1/admin/users/<account_id>/unblock"): "admin",
    ("POST", "/api/v1/admin/users/<account_id>/disable-totp"): "admin",
    ("POST", "/api/v1/admin/users/<account_id>/resend-invite"): "admin",
    ("DELETE", "/api/v1/admin/users/<account_id>/invite"): "admin",
    # edits of another account (smsgw/useredits.py)
    ("PUT", "/api/v1/admin/users/<account_id>/profile"): "admin", ("POST", "/api/v1/admin/users/<account_id>/password"): "admin",
    ("DELETE", "/api/v1/admin/users/<account_id>/totp"): "admin", ("GET", "/api/v1/admin/users/<account_id>/google"): "admin",
    ("DELETE", "/api/v1/admin/users/<account_id>/google/<link_id>"): "admin",
    ("POST", "/api/v1/admin/devices/<device_id>/block"): "admin",
    ("POST", "/api/v1/admin/devices/<device_id>/unblock"): "admin",
    ("DELETE", "/api/v1/admin/devices/<device_id>"): "admin",
    ("GET", "/api/v1/admin/fcm"): "admin", ("PUT", "/api/v1/admin/fcm"): "admin",
    ("DELETE", "/api/v1/admin/fcm"): "admin", ("DELETE", "/api/v1/admin/fcm/client-options"): "admin",
    ("GET", "/api/v1/admin/setup-status"): "admin", ("POST", "/api/v1/admin/fcm/reinit"): "admin",
    ("GET", "/api/v1/admin/email"): "admin", ("PUT", "/api/v1/admin/email"): "admin",
    ("DELETE", "/api/v1/admin/email"): "admin", ("POST", "/api/v1/admin/email/test"): "admin",
    ("GET", "/api/v1/admin/auth"): "admin", ("PUT", "/api/v1/admin/auth"): "admin",
    ("GET", "/api/v1/admin/audit"): "admin",
    # ---- user ----
    ("GET", "/"): "user", ("GET", "/devices"): "user", ("GET", "/devices/pair"): "user",
    ("GET", "/api/v1/events"): "user", ("GET", "/api/v1/pairing/<pairing_id>"): "user",
    ("GET", "/webhooks"): "user", ("GET", "/tokens"): "user", ("GET", "/conversation/<path:number>"): "user", ("GET", "/conversations"): "user",
    ("POST", "/api/v1/devices/pair"): "user", ("GET", "/api/v1/devices"): "user",
    ("PATCH", "/api/v1/devices/<device_id>"): "user", ("DELETE", "/api/v1/devices/<device_id>"): "user",
    ("POST", "/api/v1/devices/<device_id>/probe"): "user", ("POST", "/api/v1/devices/<device_id>/resync"): "user",
    ("PUT", "/api/v1/account/default-device"): "user",
    ("GET", "/api/v1/contacts"): "user", ("DELETE", "/api/v1/contacts"): "user",
    ("POST", "/api/v1/contacts"): "user", ("PUT", "/api/v1/contacts/<contact_id>"): "user", ("DELETE", "/api/v1/contacts/<contact_id>"): "user",
    ("GET", "/contacts"): "user",
    ("GET", "/api/v1/device/contacts/changes"): "device", ("POST", "/api/v1/device/contacts/changes/result"): "device",
    ("POST", "/api/v1/devices/<device_id>/contacts/sync"): "user",
    ("DELETE", "/api/v1/devices/<device_id>/contacts"): "user",
    ("DELETE", "/api/v1/devices/<device_id>/alerts/<kind>"): "user",          # Task 74b
    ("POST", "/api/v1/messages"): "user", ("GET", "/api/v1/messages"): "user",
    ("GET", "/api/v1/messages/<job_id>"): "user",
    ("DELETE", "/api/v1/messages/<entry_id>"): "user", ("PUT", "/api/v1/messages/<entry_id>/star"): "user",
    ("DELETE", "/api/v1/messages/<entry_id>/star"): "user", ("POST", "/api/v1/conversations/read"): "user",
    ("POST", "/api/v1/conversations/delete"): "user", ("GET", "/api/v1/conversations"): "user",
    ("GET", "/api/v1/search"): "user",
    ("POST", "/api/v1/attachments"): "user", ("GET", "/api/v1/attachments/<id>"): "user",
    ("DELETE", "/api/v1/attachments/<id>"): "user",
    ("POST", "/api/v1/tokens"): "user", ("GET", "/api/v1/tokens"): "user",
    ("DELETE", "/api/v1/tokens/<token_id>"): "user", ("DELETE", "/api/v1/tokens/current"): "user",
    ("GET", "/api/v1/account/mobile"): "user", ("PUT", "/api/v1/account/mobile"): "user",
    ("DELETE", "/api/v1/account/mobile"): "user",
    ("POST", "/api/v1/webhooks"): "user", ("GET", "/api/v1/webhooks"): "user",
    ("PATCH", "/api/v1/webhooks/<webhook_id>"): "user", ("DELETE", "/api/v1/webhooks/<webhook_id>"): "user",
    ("GET", "/api/v1/webhooks/<webhook_id>/deliveries"): "user",
    ("POST", "/api/v1/webhooks/<webhook_id>/test"): "user",
}
PAGE_EXCEPTIONS = {"/admin/accounts", "/admin"}      # redirects for admins


def _app_routes(app):
    out = set()
    for r in app.url_map.iter_rules():
        for m in r.methods - {"HEAD", "OPTIONS"}:
            out.add((m, r.rule))
    return out


def _fill(rule):
    return re.sub(r"<(?:path:)?[a-z_]+>", "x", rule)


def _is_page(rule):
    return not rule.startswith("/api/") and not rule.startswith("/static/") and rule != "/healthz"


def test_route_classification_is_exhaustive(env):
    actual = _app_routes(env.app)
    assert actual - set(ROUTES) == set(), "unclassified routes: classify them in ROUTES"
    assert set(ROUTES) - actual == set(), "ROUTES lists routes that no longer exist"
    assert set(ROUTES.values()) <= {"public", "device", "shared", "admin", "user"}


def _user_routes():
    return [(m, r) for (m, r), k in ROUTES.items() if k == "user"]


def _admin_routes():
    return [(m, r) for (m, r), k in ROUTES.items() if k == "admin"]


def _call(client, csrf, method, rule):
    kw = {"headers": csrf}
    if method in ("POST", "PUT", "PATCH", "DELETE") and _is_page(rule) is False:
        kw["json"] = {}
    return client.open(_fill(rule), method=method, **kw)


@pytest.mark.parametrize("method,rule", _user_routes())
def test_admin_forbidden_on_every_user_route(env, method, rule):
    r = _call(env.admin, env.acsrf, method, rule)
    if _is_page(rule):
        assert r.status_code == 302 and r.headers["Location"] == "/admin/users", (method, rule, r.status_code)
    else:
        assert r.status_code == 403, (method, rule, r.status_code)
        assert r.json["error"] == "admin_cannot_use_user_features"


def test_admin_api_token_also_forbidden_on_user_routes(env):
    # a token minted before the role split (or by the CLI) must not let an admin use user features
    raw, _ = env.ns.services.tokens.issue_token_ex(env.account("boss").id, {"send", "read"}, None, "old")
    h = {"Authorization": f"Bearer {raw}"}
    c = env.app.test_client()
    for r in (c.get("/api/v1/devices", headers=h), c.get("/api/v1/messages", headers=h),
              c.post("/api/v1/messages", headers=h, json={"to": "+61400000001", "text": "x"})):
        assert r.status_code == 403 and r.json["error"] == "admin_cannot_use_user_features"


@pytest.mark.parametrize("method,rule", _admin_routes())
def test_user_forbidden_on_every_admin_route(env, method, rule):
    c, csrf = env.user("u1")
    r = _call(c, csrf, method, rule)
    assert r.status_code == 403, (method, rule, r.status_code)
    if not _is_page(rule):
        assert r.json["error"] in ("admin only", "admin_only")


def test_anonymous_gets_401_or_login_redirect(env):
    anon = env.app.test_client()
    assert anon.get("/api/v1/admin/users").status_code == 401
    assert anon.get("/api/v1/devices").status_code == 401
    assert anon.get("/admin/users").headers["Location"] == "/login"


def test_admin_pages_and_redirects(env):
    a = env.admin
    assert a.get("/admin").headers["Location"] == "/admin/users"
    assert a.get("/admin/accounts").headers["Location"] == "/admin/users"
    for p in ("/", "/devices", "/devices/pair", "/webhooks", "/tokens", "/conversations", "/conversation/+61400000001"):
        r = a.get(p)
        assert r.status_code == 302 and r.headers["Location"] == "/admin/users", p
    for p in ("/admin/users", "/admin/settings", "/admin/fcm", "/admin/auth", "/admin/email", "/admin/audit",
              "/account/security"):
        assert a.get(p).status_code == 200, p


def _nav_hrefs(html):
    nav = re.search(r"<nav[^>]*>(.*?)</nav>", html, re.S).group(1)
    return re.findall(r'<a [^>]*?href="([^"]+)"', nav)


def test_admin_nav_has_only_users_and_settings(env):
    for path in ("/admin/users", "/admin/settings", "/admin/fcm", "/admin/auth", "/admin/email", "/admin/audit",
                 "/account/security"):
        html = env.admin.get(path).get_data(as_text=True)
        assert _nav_hrefs(html) == ["/admin/users", "/admin/settings"], path
        header = re.search(r"<header.*?</header>", html, re.S).group(0)
        for bad in ('href="/"', 'href="/devices', 'href="/webhooks', 'href="/tokens', "/conversation"):
            assert bad not in header, (path, bad)
        assert "Messages" not in header and "API tokens" not in header


def test_user_nav_has_no_admin_entries(env):
    c, _ = env.user("u1")
    html = c.get("/").get_data(as_text=True)
    assert _nav_hrefs(html) == ["/", "/conversations", "/contacts", "/devices", "/webhooks", "/tokens"]
    assert "/admin" not in re.search(r"<header.*?</header>", html, re.S).group(0)


def test_user_cannot_see_admin_pages_at_all(env):
    c, _ = env.user("u1")
    for p in ("/admin", "/admin/users", "/admin/settings", "/admin/accounts", "/admin/audit"):
        assert c.get(p).status_code == 403, p
