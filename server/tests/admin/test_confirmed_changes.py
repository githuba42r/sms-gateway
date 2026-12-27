"""A signed-in user's OWN changes (name, username, password, two-factor on and off, local password removed, Google account
unlinked) need no current password and no authenticator code, but wait for an emailed link (ownchanges.py, kinds ``own_*``, 8 hours,
single use) when the account has a VERIFIED email and outgoing mail works. The link page (GET /approve/<token>) changes nothing;
the POST to /api/v1/account/approve applies or drops the change. Without a verified address or outgoing mail the routes keep the
password (+ code) authorisation and apply at once. A new email address keeps its verification link to the NEW address (8 hours)."""
import re

import pytest

from e2e_helpers import USER_PW
from smsgw import totp
from smsgw.identity import verify_password
from smsgw.mail import FakeMailer

from .conftest import Env
from smsgw.api import web

from .test_google_links import CFG, TOKENS, link

NEW_PW = "a brand new passphrase"
LINK = re.compile(r"https://sms\.example\.com/approve/([A-Za-z0-9_-]+)")
INFO_URL, DECIDE_URL = "/api/v1/account/approve/info", "/api/v1/account/approve"
HOURS8 = 8 * 3600


@pytest.fixture
def menv(tmp_path):
    """An Env whose outgoing email works (FakeMailer at ``menv.fm``)."""
    fm = FakeMailer()
    e = Env(tmp_path, mailer=fm)
    e.fm = fm
    e.deliver = lambda: e.ns.services.mail.deliver_due(e.clock.t)
    return e


@pytest.fixture
def gm(tmp_path, monkeypatch):
    """Google sign-in enabled and configured (see test_google_links.g) AND outgoing email working."""
    fm = FakeMailer()
    e = Env(tmp_path, mailer=fm)
    e.fm = fm
    e.deliver = lambda: e.ns.services.mail.deliver_due(e.clock.t)
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)

    def verifier(token, request, audience):
        if token not in TOKENS:
            raise ValueError("bad token")
        return {"aud": audience, **TOKENS[token]}
    e.ns.services.firebase._verifier = verifier
    r = e.admin.put("/api/v1/admin/auth", headers=e.acsrf, json={"firebase_enabled": True, "project_id": "proj-x", "web_config": CFG})
    assert r.status_code == 200, r.json
    return e


def _alice(env, verified=True, email="alice@example.com"):
    c, h = env.user("alice", email=email)
    a = env.account("alice")
    if verified:
        env.ns.repos.accounts.set_email(a.id, email, verified=True)
    return c, h, a.id


def _post_pw(c, h, new=NEW_PW, **kw):
    return c.post("/api/v1/account/password", headers=h, json={"new_password": new, "confirm_password": new, **kw})


def _link(env, to="alice@example.com"):
    env.deliver()
    found = LINK.findall("\n".join(m["text"] for m in env.fm.to(to)))
    assert found, "no confirmation link mailed"
    return found[-1]


def _hash(env, uid):
    return env.ns.repos.accounts.get(uid).password_hash


def _tokens(env, uid, kind):
    from sqlalchemy import text
    with env.ns.engine.connect() as cn:
        return cn.execute(text("SELECT meta, used_ts FROM account_tokens WHERE account_id=:a AND kind=:k"),
                          {"a": uid, "k": kind}).fetchall()


def _begin_totp(c, h):
    return c.post("/api/v1/account/totp/begin", headers=h).json["secret"]


def _approve(env, tok, decision="approve"):
    return env.app.test_client().post(DECIDE_URL, json={"token": tok, "decision": decision})


def _enable_totp(env, c, h):
    secret = _begin_totp(c, h)
    env.clock.t += 30
    assert c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, env.clock())}).status_code in (200, 202)
    return secret


# ---- password ----
def test_password_change_needs_no_current_password_and_waits_for_the_link(menv):
    c, h, uid = _alice(menv)
    before = _hash(menv, uid)
    r = _post_pw(c, h)                                                          # no current_password, no code
    assert r.status_code == 202 and r.json == {"pending": True, "email": "al***@example.com", "expires_in": HOURS8}
    assert _hash(menv, uid) == before                                           # nothing changed yet
    rows = _tokens(menv, uid, "own_pw")
    assert len(rows) == 1 and NEW_PW not in rows[0][0] and rows[0][1] is None      # a hash is parked, never the plaintext
    tok = _link(menv)
    anon = menv.app.test_client()
    assert anon.get(f"/approve/{tok}").status_code == 200                       # the page itself changes nothing
    info = anon.post(INFO_URL, json={"token": tok}).json
    assert info["action"] == "password" and info["summary"] == "set a new password" and "problem" not in info
    assert "hash" not in str(info) and NEW_PW not in str(info)
    assert _hash(menv, uid) == before
    ok = anon.post(DECIDE_URL, json={"token": tok, "decision": "approve"})
    assert ok.status_code == 200 and ok.json["ok"] is True and ok.json["signed_out"] is True
    assert verify_password(NEW_PW, _hash(menv, uid))
    assert c.get("/api/v1/account/security").status_code == 401                 # the other browser was signed out
    assert menv.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": NEW_PW}).status_code == 200
    (e,) = menv.ns.services.audit.list(action="account.password.approved")
    assert "via=email_link" in e["detail"] and NEW_PW not in str(e)


def test_a_signed_in_browser_that_approves_stays_signed_in(menv):
    c, h, uid = _alice(menv)
    _post_pw(c, h)
    tok = _link(menv)
    assert c.post(DECIDE_URL, headers=h, json={"token": tok, "decision": "approve"}).status_code == 200
    assert c.get("/api/v1/account/security").status_code == 200


def test_password_link_is_single_use(menv):
    c, h, uid = _alice(menv)
    _post_pw(c, h)
    tok = _link(menv)
    assert _approve(menv, tok).status_code == 200
    assert _approve(menv, tok).status_code == 400


def test_link_expires_after_8_hours_and_nothing_is_changed(menv):
    c, h, uid = _alice(menv)
    before = _hash(menv, uid)
    _post_pw(c, h)
    tok = _link(menv)
    menv.clock.t += HOURS8 - 60
    assert menv.app.test_client().post(INFO_URL, json={"token": tok}).status_code == 200      # still live just before
    menv.clock.t += 120
    r = _approve(menv, tok)
    assert r.status_code == 400 and r.json["error"] == "invalid_or_expired"
    assert _hash(menv, uid) == before


def test_declining_drops_the_change(menv):
    c, h, uid = _alice(menv)
    before = _hash(menv, uid)
    _post_pw(c, h)
    tok = _link(menv)
    assert _approve(menv, tok, "decline").json["decision"] == "decline"
    assert _hash(menv, uid) == before and _approve(menv, tok).status_code == 400
    assert menv.ns.services.audit.list(action="account.password.declined")


def test_link_refused_when_the_password_changed_since(menv):
    c, h, uid = _alice(menv)
    _post_pw(c, h)
    tok = _link(menv)
    menv.ns.repos.accounts.set_password_hash(uid, menv.ns.services.accounts.hash_password("another passphrase!"))
    r = _approve(menv, tok)
    assert r.status_code == 400 and r.json["error"] == "invalid_or_expired"
    assert verify_password("another passphrase!", _hash(menv, uid))


def test_link_refused_when_sessions_were_revoked_since(menv):
    c, h, uid = _alice(menv)
    _post_pw(c, h)
    tok = _link(menv)
    menv.ns.repos.accounts.bump_session_epoch(uid)                              # the epoch moved: stale
    assert _approve(menv, tok).status_code == 400


def test_link_refused_when_the_email_changed_since(menv):
    c, h, uid = _alice(menv)
    _post_pw(c, h)
    tok = _link(menv)
    menv.ns.repos.accounts.set_email(uid, "other@example.com", verified=True)
    assert _approve(menv, tok).status_code == 400


def test_a_newer_request_kills_the_older_link(menv):
    c, h, uid = _alice(menv)
    _post_pw(c, h)
    old = _link(menv)
    assert _post_pw(c, h, new="the second passphrase").status_code == 202
    assert _approve(menv, old).status_code == 400


def test_password_change_without_verified_email_keeps_the_current_password(menv):
    c, h, uid = _alice(menv, verified=False)
    r = _post_pw(c, h)                                                          # no current password: refused
    assert r.status_code == 403 and r.json["error"] == "invalid_credentials"
    assert _post_pw(c, h, current_password=USER_PW).status_code == 200
    assert verify_password(NEW_PW, _hash(menv, uid))
    menv.deliver()
    assert not LINK.search("\n".join(m["text"] for m in menv.fm.sent))


def test_password_change_without_smtp_keeps_the_current_password(env):
    c, h = env.user("alice")
    assert _post_pw(c, h).status_code == 403
    r = _post_pw(c, h, current_password=USER_PW)
    assert r.status_code == 200 and r.json == {"ok": True}
    assert verify_password(NEW_PW, env.account("alice").password_hash)


def test_password_change_requests_are_rate_limited(menv):
    c, h, uid = _alice(menv)
    codes = [_post_pw(c, h, new=f"passphrase number {i}").status_code for i in range(11)]
    assert codes[:10] == [202] * 10 and codes[10] == 429


def test_approve_endpoints_are_rate_limited_and_need_no_csrf(menv):
    a = menv.app.test_client()
    codes = {a.post(INFO_URL, json={"token": "x" * 30}).status_code for _ in range(31)}
    assert codes == {400, 429}


# ---- name and username ----
def test_name_and_username_wait_for_the_link(menv):
    c, h, uid = _alice(menv)
    r = c.put("/api/v1/account/profile", headers=h, json={"display_name": "Alice A", "username": "alice2"})
    assert r.status_code == 202 and r.json["pending"] is True and r.json["changed"] == ["display_name", "username"]
    a = menv.ns.repos.accounts.get(uid)
    assert a.username == "alice" and a.display_name != "Alice A"
    tok = _link(menv)
    info = menv.app.test_client().post(INFO_URL, json={"token": tok}).json
    assert [(f["field"], f["to"]) for f in info["fields"]] == [("display name", "Alice A"), ("username", "alice2")]
    assert _approve(menv, tok).status_code == 200
    a = menv.ns.repos.accounts.get(uid)
    assert a.username == "alice2" and a.display_name == "Alice A"
    (e,) = menv.ns.services.audit.list(action="account.profile.approved")
    assert "fields=display_name,username" in e["detail"] and "alice2" not in str(e)


def test_username_taken_meanwhile_is_refused_at_approval(menv):
    c, h, uid = _alice(menv)
    c.put("/api/v1/account/profile", headers=h, json={"username": "alice2"})
    tok = _link(menv)
    menv.user("bob")
    menv.ns.repos.accounts.update_profile(menv.account("bob").id, username="alice2")
    r = _approve(menv, tok)
    assert r.status_code == 409 and r.json["error"] == "username_taken"
    assert menv.ns.repos.accounts.get(uid).username == "alice"


def test_username_taken_is_refused_at_the_request(menv):
    c, h, uid = _alice(menv)
    menv.user("bob")
    r = c.put("/api/v1/account/profile", headers=h, json={"username": "bob"})
    assert r.status_code == 409 and r.json["error"] == "username_taken"
    menv.deliver()
    assert not menv.fm.to("alice@example.com")


def test_an_unchanged_name_sends_nothing(menv):
    c, h, uid = _alice(menv)
    r = c.put("/api/v1/account/profile", headers=h, json={"username": "alice"})
    assert r.status_code == 200 and r.json["changed"] == []
    menv.deliver()
    assert not menv.fm.to("alice@example.com")


def test_rename_without_verified_email_keeps_the_password(menv):
    c, h, uid = _alice(menv, verified=False)
    assert c.put("/api/v1/account/profile", headers=h, json={"username": "alice2"}).status_code == 403
    r = c.put("/api/v1/account/profile", headers=h, json={"username": "alice2", "password": USER_PW})
    assert r.status_code == 200 and r.json["username"] == "alice2"


# ---- two-factor ----
def test_two_factor_setup_waits_for_the_link_then_activates(menv):
    c, h, uid = _alice(menv)
    secret = _begin_totp(c, h)
    r = c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, menv.clock())})
    assert r.status_code == 202 and r.json["pending"] is True and r.json["email"] == "al***@example.com"
    assert "recovery_codes" not in r.json
    a = menv.ns.repos.accounts.get(uid)
    assert not a.totp_enabled and a.totp_secret_enc                             # nothing active; the pending secret is kept
    tok = _link(menv)
    anon = menv.app.test_client()
    assert anon.get(f"/approve/{tok}").status_code == 200
    assert not menv.ns.repos.accounts.get(uid).totp_enabled                     # GET changes nothing
    ok = anon.post(DECIDE_URL, json={"token": tok, "decision": "approve"})
    assert ok.status_code == 200 and len(ok.json["recovery_codes"]) >= 8        # shown once, on the approval page
    assert menv.ns.repos.accounts.get(uid).totp_enabled
    assert anon.post(DECIDE_URL, json={"token": tok, "decision": "approve"}).status_code == 400      # single use
    assert c.get("/api/v1/account/security").status_code == 401                 # the other browser's session ended


def test_two_factor_link_expires(menv):
    c, h, uid = _alice(menv)
    secret = _begin_totp(c, h)
    c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, menv.clock())})
    tok = _link(menv)
    menv.clock.t += HOURS8 + 60
    assert _approve(menv, tok).status_code == 400
    assert not menv.ns.repos.accounts.get(uid).totp_enabled


def test_two_factor_link_refused_when_the_setup_was_restarted(menv):
    c, h, uid = _alice(menv)
    secret = _begin_totp(c, h)
    c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, menv.clock())})
    tok = _link(menv)
    _begin_totp(c, h)                                                           # a new secret replaces the pending one
    r = _approve(menv, tok)
    assert r.status_code == 409 and r.json["error"] == "enrolment_changed"
    assert not menv.ns.repos.accounts.get(uid).totp_enabled
    assert "problem" in menv.app.test_client().post(INFO_URL, json={"token": tok}).json


def test_two_factor_without_verified_email_activates_at_once(env):
    c, h = env.user("alice")
    secret = _begin_totp(c, h)
    r = c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, env.clock())})
    assert r.status_code == 200 and r.json["recovery_codes"]
    assert env.account("alice").totp_enabled


def test_a_wrong_two_factor_code_neither_activates_nor_sends(menv):
    c, h, uid = _alice(menv)
    _begin_totp(c, h)
    r = c.post("/api/v1/account/totp/confirm", headers=h, json={"code": "000000"})
    assert r.status_code == 422 and r.json["error"] == "invalid_code"
    menv.deliver()
    assert not menv.fm.sent and not menv.ns.repos.accounts.get(uid).totp_enabled



def _same_session(env, c, uid):
    """activate() above ends every session (as it does in production); the browser under test stays signed in."""
    with c.session_transaction() as sess:
        sess["epoch"] = env.ns.repos.accounts.get(uid).session_epoch


def test_two_factor_off_by_link(menv):
    c, h, uid = _alice(menv)
    secret = _begin_totp(c, h)
    a = menv.ns.repos.accounts.get(uid)
    step = totp.verify(secret, totp.code_at(secret, menv.clock()), menv.clock())
    menv.ns.services.twofactor.activate(a, step)
    _same_session(menv, c, uid)
    r = c.post("/api/v1/account/totp/disable", headers=h, json={})              # no password, no code
    assert r.status_code == 202 and r.json["pending"] is True
    assert menv.ns.repos.accounts.get(uid).totp_enabled
    tok = _link(menv)
    assert menv.app.test_client().post(INFO_URL, json={"token": tok}).json["summary"] == "turn off two-factor authentication"
    assert _approve(menv, tok).status_code == 200
    assert not menv.ns.repos.accounts.get(uid).totp_enabled


def test_two_factor_off_without_verified_email_needs_password_and_code(menv):
    c, h, uid = _alice(menv, verified=False)
    secret = _begin_totp(c, h)
    step = totp.verify(secret, totp.code_at(secret, menv.clock()), menv.clock())
    menv.ns.services.twofactor.activate(menv.ns.repos.accounts.get(uid), step)
    _same_session(menv, c, uid)
    assert c.post("/api/v1/account/totp/disable", headers=h, json={}).status_code == 403
    menv.clock.t += 60
    r = c.post("/api/v1/account/totp/disable", headers=h,
               json={"password": USER_PW, "code": totp.code_at(secret, menv.clock())})
    assert r.status_code == 200 and not menv.ns.repos.accounts.get(uid).totp_enabled


def _link_count(env):
    env.deliver()
    return len(LINK.findall("\n".join(m["text"] for m in env.fm.sent)))


# ---- local password removed (needs a linked Google account) ----
def test_remove_password_by_link_removes_the_password_and_two_factor(gm):
    c, h, uid = _alice(gm)
    assert link(c, h, "g-alice").status_code == 201
    r = c.post("/api/v1/account/password/remove", headers=h, json={})           # no password, no code
    assert r.status_code == 202 and r.json["pending"] is True
    assert _hash(gm, uid)                                                       # nothing removed yet
    tok = _link(gm)
    assert _approve(gm, tok).status_code == 200
    a = gm.ns.repos.accounts.get(uid)
    assert a.password_hash is None and not a.totp_enabled


def test_remove_password_needs_a_google_link(gm):
    c, h, uid = _alice(gm)
    r = c.post("/api/v1/account/password/remove", headers=h, json={})
    assert r.status_code == 409 and r.json["error"] == "no_google_link"
    assert _link_count(gm) == 0


def test_remove_password_without_verified_email_keeps_the_password(gm):
    c, h, uid = _alice(gm, verified=False)
    assert link(c, h, "g-alice").status_code == 201
    assert c.post("/api/v1/account/password/remove", headers=h, json={}).status_code == 403
    assert c.post("/api/v1/account/password/remove", headers=h, json={"current_password": USER_PW}).status_code == 200
    assert gm.ns.repos.accounts.get(uid).password_hash is None


# ---- Google accounts ----
def test_linking_a_google_account_needs_no_email(gm):
    c, h, uid = _alice(gm)
    assert link(c, h, "g-alice").status_code == 201
    assert len(gm.ns.repos.google_links.list_for_account(uid)) == 1
    assert _link_count(gm) == 0


def test_unlinking_a_google_account_waits_for_the_link(gm):
    c, h, uid = _alice(gm)
    lid = link(c, h, "g-alice").json["id"]
    r = c.delete(f"/api/v1/account/google/{lid}", headers=h)
    assert r.status_code == 202 and r.json["pending"] is True and r.json["expires_in"] == HOURS8
    assert len(gm.ns.repos.google_links.list_for_account(uid)) == 1             # still linked
    tok = _link(gm)
    info = gm.app.test_client().post(INFO_URL, json={"token": tok}).json
    assert info["action"] == "google_unlink" and info["google"] == "alice.g@gmail.com"
    assert _approve(gm, tok).status_code == 200
    assert gm.ns.repos.google_links.list_for_account(uid) == []


def test_unlinking_the_last_google_account_of_a_user_with_a_password_but_no_email_needs_credentials(gm):
    c, h = gm.user("alice")                                                     # a password, no email address
    lid = link(c, h, "g-alice").json["id"]
    r = c.delete(f"/api/v1/account/google/{lid}", headers=h)
    assert r.status_code == 409 and r.json["error"] == "needs_credentials"


def test_unlink_without_verified_email_applies_at_once(gm):
    c, h, uid = _alice(gm, verified=False)
    lid = link(c, h, "g-alice").json["id"]
    assert c.delete(f"/api/v1/account/google/{lid}", headers=h).json == {"ok": True}
    assert gm.ns.repos.google_links.list_for_account(uid) == []


# ---- email change ----
def test_own_email_change_needs_no_password_with_a_verified_address(menv):
    c, h, uid = _alice(menv)
    r = c.post("/api/v1/account/email", headers=h, json={"new_email": "new@example.com"})
    assert r.status_code == 202 and r.json["pending"] is True and r.json["email"] == "n***@example.com"
    assert r.json["expires_in"] == HOURS8
    assert menv.ns.repos.accounts.get(uid).email == "alice@example.com"        # unchanged until the link is used
    menv.deliver()
    assert "8 hours" in "\n".join(m["text"] for m in menv.fm.to("new@example.com"))


def test_own_email_change_without_a_verified_address_keeps_the_password(menv):
    c, h, uid = _alice(menv, verified=False)
    assert c.post("/api/v1/account/email", headers=h, json={"new_email": "new@example.com"}).status_code == 403
    r = c.post("/api/v1/account/email", headers=h, json={"new_email": "new@example.com", "password": USER_PW})
    assert r.status_code == 202 and r.json["pending"] is True
