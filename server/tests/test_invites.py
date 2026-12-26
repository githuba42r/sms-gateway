"""Signup with email verification, admin invitations, Google linking, link pages (Task 21)."""
import hashlib
import re
from types import SimpleNamespace

import pytest

from e2e_helpers import admin_session, make_app
from jobs.conftest import Clock
from smsgw.db.repos import Account
from smsgw.identity import FirebaseIdentity
from smsgw.mail import FakeMailer
from smsgw.twofactor import TwoFactorService

PW = "correct horse battery"
NEWPW = "another long passphrase"
LINK = re.compile(r"https://sms\.example\.com/(invite|verify-email|totp/recover)/([A-Za-z0-9_-]+)")


def build(tmp_path, *, smtp=True, **settings):
    clock, fm = Clock(), (FakeMailer() if smtp else None)
    app, *_ = make_app(tmp_path, clock, mailer=fm, settings=settings)
    admin = app.test_client()
    csrf = admin_session(admin)
    ns = app.extensions["smsgw"]
    return SimpleNamespace(app=app, clock=clock, fm=fm, admin=admin, csrf=csrf, ns=ns, repos=ns.repos,
                           deliver=lambda: ns.services.mail.deliver_due(clock.t))


def link_for(w, to, kind=None):
    w.deliver()
    for m in reversed(w.fm.to(to)):
        found = LINK.search(m["text"])
        if found and (kind is None or found.group(1) == kind):
            return found.group(1), found.group(2)
    raise AssertionError(f"no link mailed to {to}: {[m['subject'] for m in w.fm.sent]}")


def signup(client, username="dana", email="Dana@Example.com", pw=PW):
    return client.post("/api/v1/auth/signup", json={"username": username, "email": email, "password": pw})


def login(client, username, pw=PW):
    return client.post("/api/v1/auth/login", json={"username": username, "password": pw})


def invite(w, username="ivy", email="ivy@example.com", role="user"):
    return w.admin.post("/api/v1/admin/users", headers=w.csrf, json={"username": username, "email": email, "role": role})


# ---------------- signup ----------------
def test_signup_creates_local_account_and_requires_email_verification_when_smtp_configured(tmp_path):
    w = build(tmp_path)                                   # approval required (default)
    anon = w.app.test_client()
    r = signup(anon)
    assert r.status_code == 201 and r.json["status"] == "unverified" and "id" not in r.json
    a = w.repos.accounts.by_username("dana")
    assert (a.status, a.email, a.email_norm, a.email_verified) == ("unverified", "Dana@Example.com", "dana@example.com", False)
    assert a.password_hash and not a.google_linked
    assert login(anon, "dana").status_code == 401                       # cannot sign in unverified
    kind, tok = link_for(w, "Dana@Example.com")
    assert kind == "verify-email"
    v = anon.post("/api/v1/auth/verify-email", json={"token": tok})
    assert v.status_code == 200 and v.json["status"] == "pending"        # then the existing approval step
    a = w.repos.accounts.by_username("dana")
    assert a.status == "pending" and a.email_verified is True
    assert login(anon, "dana").status_code == 401
    assert anon.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400   # single use
    w.admin.post(f"/api/v1/admin/accounts/{a.id}/approve", headers=w.csrf)
    assert login(anon, "dana").status_code == 200


def test_signup_verification_goes_straight_to_active_without_approval(tmp_path):
    w = build(tmp_path, signup_requires_approval=False)
    anon = w.app.test_client()
    assert signup(anon).json["status"] == "unverified"
    _, tok = link_for(w, "dana@example.com")
    assert anon.post("/api/v1/auth/verify-email", json={"token": tok}).json["status"] == "active"
    assert login(anon, "dana").status_code == 200


def test_verification_link_expires_after_24h(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    signup(anon)
    _, tok = link_for(w, "dana@example.com")
    w.clock.t += 24 * 3600 + 1
    assert anon.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400
    assert w.repos.accounts.by_username("dana").status == "unverified"


def test_signup_without_smtp_skips_verification(tmp_path):
    w = build(tmp_path, smtp=False)
    r = signup(w.app.test_client())
    assert r.status_code == 201 and r.json["status"] == "pending"
    assert w.repos.accounts.by_username("dana").email_verified is False
    assert w.repos.outbox.due(10**9) == []
    page = w.app.test_client().get("/signup").get_data(as_text=True)
    assert "not be asked to verify" in page or "not verified" in page          # the page says so plainly


def test_signup_page_states_verification_when_smtp_configured(tmp_path):
    w = build(tmp_path)
    page = w.app.test_client().get("/signup").get_data(as_text=True)
    assert "verification link" in page and 'name="email"' in page


def test_signup_requires_a_valid_email(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    for bad in (None, "", "nope", "a@b", "x@y.zz\r\nBcc: e@e.ee"):
        body = {"username": "dana", "password": PW}
        if bad is not None:
            body["email"] = bad
        assert anon.post("/api/v1/auth/signup", json=body).status_code == 400
    assert w.repos.accounts.by_username("dana") is None


def test_signup_duplicate_email_gets_the_same_generic_answer(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    first = signup(anon, "dana", "dana@example.com")
    again = signup(anon, "eve", "DANA@example.com")                      # same address, other case + username
    assert again.status_code == first.status_code == 201 and again.json == first.json
    assert w.repos.accounts.by_username("eve") is None                   # nothing created
    w.deliver()
    assert len(w.fm.sent) == 1                                           # and nothing mailed to a stranger twice
    assert signup(anon, "dana", "other@example.com").status_code == 409  # username duplicates keep the old answer


def test_signup_disabled_returns_403(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    anon = w.app.test_client()
    assert signup(anon).status_code == 403
    assert anon.get("/signup").status_code == 404
    assert w.repos.accounts.by_username("dana") is None


# ---------------- admin invitations ----------------
def test_admin_create_sends_invitation_with_single_use_link(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    r = invite(w, role="admin")
    assert r.status_code == 201 and "invite_link" not in r.json and r.json["id"]   # mailed, not shown
    a = w.repos.accounts.get(r.json["id"])
    assert (a.status, a.role, a.password_hash, a.email_verified) == ("invited", "admin", None, False)
    kind, tok = link_for(w, "ivy@example.com")
    assert kind == "invite"
    anon = w.app.test_client()
    assert login(anon, "ivy").status_code == 401 and login(anon, "ivy", "").status_code == 401   # no password yet
    ok = anon.post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW})
    assert ok.status_code == 200 and ok.json["csrf_token"] and ok.json["account"]["username"] == "ivy"
    assert anon.get("/api/v1/auth/csrf").status_code == 200              # signed in
    a = w.repos.accounts.get(r.json["id"])
    assert (a.status, a.role, a.email_verified) == ("active", "admin", True)    # the admin's role is kept
    assert login(w.app.test_client(), "ivy", NEWPW).status_code == 200


def test_invite_set_password_activates_account_and_token_dies(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    invite(w)
    _, tok = link_for(w, "ivy@example.com")
    anon = w.app.test_client()
    short = anon.post("/api/v1/auth/invite/accept", json={"token": tok, "password": "short"})
    assert short.status_code == 400                                       # policy; the token is NOT burned
    assert w.repos.accounts.by_username("ivy").status == "invited"
    assert anon.post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW}).status_code == 200
    again = w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": "a different one!"})
    assert again.status_code == 400
    assert login(w.app.test_client(), "ivy", NEWPW).status_code == 200
    assert login(w.app.test_client(), "ivy", "a different one!").status_code == 401
    rows = w.repos.account_tokens
    assert rows.consume(hashlib.sha256(tok.encode()).hexdigest(), ("invite",), now=1) is None


def test_invite_stores_only_the_hash_and_token_is_long(tmp_path):
    w = build(tmp_path, smtp=False, signup_enabled=False)
    r = invite(w)
    tok = r.json["invite_link"].rsplit("/", 1)[1]
    assert len(tok) >= 43                                                # 32 random bytes, urlsafe
    from sqlalchemy import text
    with w.ns.engine.connect() as c:
        rows = c.execute(text("select token_hash, kind, meta from account_tokens")).all()
    assert [r_[1] for r_ in rows] == ["invite"] and rows[0][0] == hashlib.sha256(tok.encode()).hexdigest()
    assert tok not in rows[0][0] and tok not in str(rows)


def test_invite_expired_and_resent_link_invalidates_old(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    uid = invite(w).json["id"]
    _, old = link_for(w, "ivy@example.com")
    anon = w.app.test_client()
    w.clock.t += 7 * 86400 + 1
    assert anon.post("/api/v1/auth/invite/accept", json={"token": old, "password": NEWPW}).status_code == 400
    r = w.admin.post(f"/api/v1/admin/users/{uid}/resend-invite", headers=w.csrf)
    assert r.status_code == 200 and "invite_link" not in r.json
    _, new = link_for(w, "ivy@example.com")
    assert new != old
    again = w.admin.post(f"/api/v1/admin/users/{uid}/resend-invite", headers=w.csrf)    # a third link
    _, newer = link_for(w, "ivy@example.com")
    assert newer != new
    assert anon.post("/api/v1/auth/invite/accept", json={"token": new, "password": NEWPW}).status_code == 400
    assert anon.post("/api/v1/auth/invite/accept", json={"token": newer, "password": NEWPW}).status_code == 200
    assert w.admin.post(f"/api/v1/admin/users/{uid}/resend-invite", headers=w.csrf).status_code == 409   # now active
    assert again.status_code == 200


def test_invite_without_smtp_shows_link_once_to_admin(tmp_path):
    w = build(tmp_path, smtp=False, signup_enabled=False)
    r = invite(w)
    assert r.status_code == 201 and r.json["invite_link"].startswith("https://sms.example.com/invite/")
    assert w.repos.outbox.due(10**9) == []
    listing = w.admin.get("/api/v1/admin/users")
    assert "invite_link" not in listing.get_data(as_text=True) and r.json["invite_link"].rsplit("/", 1)[1] not in listing.get_data(as_text=True)
    tok = r.json["invite_link"].rsplit("/", 1)[1]
    assert w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW}).status_code == 200
    r2 = invite(w, "kai", "kai@example.com")
    link2 = w.admin.post(f"/api/v1/admin/users/{r2.json['id']}/resend-invite", headers=w.csrf).json["invite_link"]
    assert link2 != r2.json["invite_link"]                               # resend: a fresh link, again shown once


def test_revoke_invitation_removes_account_and_kills_link(tmp_path):
    w = build(tmp_path, smtp=False, signup_enabled=False)
    r = invite(w)
    tok = r.json["invite_link"].rsplit("/", 1)[1]
    assert w.admin.delete(f"/api/v1/admin/users/{r.json['id']}/invite", headers=w.csrf).status_code == 200
    assert w.repos.accounts.get(r.json["id"]) is None
    assert w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW}).status_code == 400
    assert w.admin.delete(f"/api/v1/admin/users/{r.json['id']}/invite", headers=w.csrf).status_code == 404
    boss = w.repos.accounts.by_username("boss")
    assert w.admin.delete(f"/api/v1/admin/users/{boss.id}/invite", headers=w.csrf).status_code == 409   # active: refuse


def test_admin_users_endpoints_authorisation_validation_and_listing(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    anon = w.app.test_client()
    assert anon.get("/api/v1/admin/users").status_code == 401
    assert anon.post("/api/v1/admin/users", json={}).status_code in (401, 403)
    assert w.admin.post("/api/v1/admin/users", json={"username": "x", "email": "x@example.com", "role": "user"}).status_code == 403   # CSRF
    for bad in ({"username": "", "email": "x@example.com"}, {"username": "x", "email": "bad"},
                {"username": "x", "email": "x@example.com", "role": "root"},
                {"username": "firebase:abc", "email": "x@example.com"}):
        assert w.admin.post("/api/v1/admin/users", headers=w.csrf, json=bad).status_code in (400, 422), bad
    assert invite(w).status_code == 201
    assert invite(w, "ivy", "other@example.com").status_code == 409                    # username taken
    assert invite(w, "ivy2", "IVY@example.com").status_code == 409                     # email taken (admin may be told)
    uid = w.repos.accounts.by_username("ivy").id
    w.repos.accounts.set_status(uid, "active")
    from smsgw.identity import hash_password
    w.repos.accounts.set_password_hash(uid, hash_password(PW, 1000))
    uc = w.app.test_client()
    ucsrf = {"X-CSRF-Token": login(uc, "ivy").json["csrf_token"]}
    assert uc.get("/api/v1/admin/users").status_code == 403
    assert uc.post("/api/v1/admin/users", headers=ucsrf, json={"username": "q", "email": "q@example.com"}).status_code == 403
    users = w.admin.get("/api/v1/admin/users").json
    by = {u["username"]: u for u in users["users"]}
    assert by["boss"]["status"] == "active" and by["boss"]["role"] == "admin" and by["ivy"]["email"] == "ivy@example.com"
    assert users["smtp_configured"] is True and all("password" not in str(u) for u in users["users"])


def test_approve_and_reject_do_not_touch_invited_accounts(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    uid = invite(w).json["id"]
    assert w.admin.post(f"/api/v1/admin/accounts/{uid}/approve", headers=w.csrf).status_code == 409
    assert w.admin.post(f"/api/v1/admin/accounts/{uid}/reject", headers=w.csrf).status_code == 409
    assert w.repos.accounts.get(uid).status == "invited"


def test_unverified_accounts_can_be_approved_by_an_admin(tmp_path):
    w = build(tmp_path)
    signup(w.app.test_client())
    uid = w.repos.accounts.by_username("dana").id
    assert w.admin.post(f"/api/v1/admin/accounts/{uid}/approve", headers=w.csrf).status_code == 200
    assert login(w.app.test_client(), "dana").status_code == 200


def test_links_use_public_url_not_host_header(tmp_path):
    w = build(tmp_path, signup_enabled=True)
    hdr = {"Host": "evil.example.org", "X-Forwarded-Host": "evil.example.org", "Origin": "https://evil.example.org"}
    r = w.admin.post("/api/v1/admin/users", headers={**w.csrf, **{k: v for k, v in hdr.items() if k != "Host"}}, json={"username": "ivy", "email": "ivy@example.com"})
    assert r.status_code == 201
    signup(w.app.test_client(), "dana", "dana@example.com")
    w.app.test_client().post("/api/v1/auth/signup", headers=hdr, json={"username": "eli", "email": "eli@example.com", "password": PW})
    w.deliver()
    assert len(w.fm.sent) == 3
    for m in w.fm.sent:
        assert "evil.example.org" not in m["text"] and "https://sms.example.com/" in m["text"]


def test_invitation_accepted_notification(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    invite(w)
    _, tok = link_for(w, "ivy@example.com")
    w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW})
    w.deliver()
    assert any("accepted" in m["subject"].lower() for m in w.fm.to("ivy@example.com"))
    assert NEWPW not in "".join(m["text"] for m in w.fm.sent)


# ---------------- link pages ----------------
@pytest.mark.parametrize("path", ["/invite", "/verify-email"])
def test_link_pages_have_no_side_effects_and_carry_the_token(tmp_path, path):
    w = build(tmp_path, signup_enabled=False)
    invite(w)
    _, tok = link_for(w, "ivy@example.com")
    prefetch = w.app.test_client()                                        # a mail scanner opening the link
    r = prefetch.get(f"{path}/{tok}")
    assert r.status_code == 200 and f'data-token="{tok}"'.encode() in r.data
    assert r.headers["Referrer-Policy"] == "no-referrer" and r.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in r.headers
    assert tok not in r.get_data(as_text=True).replace(f'data-token="{tok}"', "")     # only in the attribute
    assert w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW}).status_code == 200
    assert w.app.test_client().get(f"{path}/bad token!").status_code == 404


def test_public_endpoints_need_no_csrf_even_with_a_session_cookie(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    invite(w)
    _, tok = link_for(w, "ivy@example.com")
    r = w.admin.post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW})   # admin's browser, no CSRF header
    assert r.status_code == 200


# ---------------- Google linking ----------------
def _fb(repos, claims, signup_enabled=False, events=None):
    return FirebaseIdentity("p", repos.accounts, signup_enabled=signup_enabled, requires_approval=False,
                            verifier=lambda t, r, audience: {"aud": audience, "user_id": "g-1", **claims},
                            account_tokens=repos.account_tokens,
                            on_event=(lambda k, a, **i: events.append((k, a.id))) if events is not None else None)


def test_google_link_by_verified_email_only(repos):
    inv = repos.accounts.create("ivy", status="invited", email="Ivy@Example.com", role="admin", now=1)
    repos.account_tokens.issue(inv.id, "invite", "h", expires_ts=10**12, now=1)
    events = []
    # unverified Google email: no link, nothing created while signup is off
    for claims in ({"email": "ivy@example.com", "email_verified": False}, {"email": "ivy@example.com"},
                   {"email": "ivy@example.com", "email_verified": "true"}):
        assert _fb(repos, claims, events=events).check({"id_token": "x"}) == (None, "signup_disabled")
    assert repos.accounts.get(inv.id).status == "invited" and repos.accounts.get(inv.id).google_linked is False
    assert repos.accounts.count() == 1
    acct, reason = _fb(repos, {"email": "IVY@example.com", "email_verified": True}, events=events).check({"id_token": "x"})
    assert reason is None and acct.id == inv.id and acct.status == "active" and acct.role == "admin"
    got = repos.accounts.get(inv.id)
    assert repos.accounts.by_google_uid("g-1").id == got.id and got.email_verified is True and got.password_hash is None
    assert events == [("invitation_accepted", inv.id)]
    assert repos.account_tokens.consume("h", ("invite",), now=2) is None           # the emailed link died with the link
    assert _fb(repos, {}).check({"id_token": "x"})[0].id == inv.id                  # later logins match by uid
    assert repos.accounts.count() == 1


def test_google_with_other_email_does_not_create_account_when_signup_off(repos):
    inv = repos.accounts.create("ivy", status="invited", email="ivy@example.com", now=1)
    acct, reason = _fb(repos, {"email": "stranger@example.com", "email_verified": True}).check({"id_token": "x"})
    assert (acct, reason) == (None, "signup_disabled")
    assert repos.accounts.count() == 1 and repos.accounts.get(inv.id).status == "invited"
    # signup on: the old behaviour (a separate firebase account), the invited one stays untouched.
    # (Once an administrator exists: Google never creates the first account, see test_firebase_never_creates_the_first_account.)
    repos.accounts.create("root", role="admin", status="active", now=1)
    acct, _ = _fb(repos, {"email": "stranger@example.com", "email_verified": True}, signup_enabled=True).check({"id_token": "x"})
    assert acct.username == "firebase:g-1" and acct.email is None
    assert repos.accounts.get(inv.id).status == "invited"


def test_google_never_links_an_existing_active_local_account(repos):
    repos.accounts.create("loc", status="active", email="loc@example.com", password_hash="h", now=1)
    acct, reason = _fb(repos, {"email": "loc@example.com", "email_verified": True}).check({"id_token": "x"})
    assert (acct, reason) == (None, "signup_disabled")
    assert repos.accounts.by_email("loc@example.com").google_linked is False


def test_login_endpoint_answers_403_signup_disabled_for_unknown_google_user(tmp_path):
    clock = Clock()
    app, *_ = make_app(tmp_path, clock, settings={"signup_enabled": False, "firebase_project_id": "p", "identity_provider": "firebase"},
                       firebase_verifier=lambda t, r, audience: {"aud": audience, "user_id": "u9", "email": "n@example.com",
                                                                 "email_verified": True})
    c = app.test_client()
    admin_session(app.test_client())
    r = c.post("/api/v1/auth/login", json={"id_token": "tok"})
    assert r.status_code == 403 and r.json["error"] == "signup_disabled"
    assert app.extensions["smsgw"].repos.accounts.count() == 1


def test_google_link_through_the_login_endpoint_activates_the_invitation(tmp_path):
    clock = Clock()
    app, *_ = make_app(tmp_path, clock, mailer=FakeMailer(),
                       settings={"signup_enabled": False, "firebase_project_id": "p", "identity_provider": "firebase"},
                       firebase_verifier=lambda t, r, audience: {"aud": audience, "user_id": "u9", "email": "ivy@example.com",
                                                                 "email_verified": True})
    admin = app.test_client()
    csrf = admin_session(admin)
    admin.post("/api/v1/admin/users", headers=csrf, json={"username": "ivy", "email": "ivy@example.com"})
    r = app.test_client().post("/api/v1/auth/login", json={"id_token": "tok"})
    assert r.status_code == 200 and r.json["account"]["username"] == "ivy"
    assert app.extensions["smsgw"].repos.accounts.by_google_uid("u9").username == "ivy"


def test_is_local_rule_for_google_linked_invited_accounts():
    mk = lambda **kw: Account(id="a", username=kw.pop("username", "ivy"), **kw)  # noqa: E731
    assert TwoFactorService.is_local(mk()) is True
    assert TwoFactorService.is_local(mk(google_link_count=1, password_hash=None)) is False        # Google-only
    assert TwoFactorService.is_local(mk(google_link_count=1, password_hash="h")) is True          # has a password: local 2FA applies
    assert TwoFactorService.is_local(mk(username="firebase:g", google_link_count=1, password_hash="h")) is False


def test_invite_page_offers_google_only_when_configured(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    invite(w)
    _, tok = link_for(w, "ivy@example.com")
    anon = w.app.test_client()
    assert "data-firebase-config" not in anon.get(f"/invite/{tok}").get_data(as_text=True)
    w.repos.settings.set("firebase_web_config", '{"apiKey":"k","projectId":"p"}')
    # the page rule is the same as the login page's (provider must be firebase and the SDK vendored)
    from smsgw.api import web
    html = anon.get(f"/invite/{tok}").get_data(as_text=True)
    assert ("data-firebase-config" in html) == (web.firebase_sdk_available() and w.ns.services.settings.identity_provider == "firebase")


# ---------------- page hygiene and the public-page rule ----------------
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
INLINE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>|<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", re.I)


@pytest.mark.parametrize("path,page,public", [("/invite/{t}", "invite", True), ("/verify-email/{t}", "verify-email", True),
                                              ("/totp/recover/{t}", "totp-recover", True),
                                              ("/password-reset/{t}", "password-reset", True),
                                              ("/signup", "signup", True), ("/admin/users", "admin-users", False)])
def test_new_pages_are_clean_and_declare_the_right_public_rule(tmp_path, path, page, public):
    w = build(tmp_path, signup_enabled=True)
    tok = "A" * 43
    client = w.app.test_client() if public else w.admin
    r = client.get(path.format(t=tok))
    assert r.status_code == 200 and f'data-page="{page}"'.encode() in r.data
    assert r.headers["Content-Security-Policy"] == CSP and r.headers["Referrer-Policy"] == "no-referrer"
    assert not INLINE.search(r.get_data(as_text=True))
    if not public:
        assert w.app.test_client().get(path.format(t=tok)).status_code == 302          # needs a session


def test_admin_users_page_is_admin_only(tmp_path):
    w = build(tmp_path)
    assert w.app.test_client().get("/admin/users").status_code == 302
