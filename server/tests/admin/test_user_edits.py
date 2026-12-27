"""Administrator edits of another account (smsgw/useredits.py): /api/v1/admin/users/<id>/profile, /password, /totp, /google.
Any account, other administrators included, never the admin's own one; a new email goes through the emailed verification (24 hours);
everything else applies at once with no confirmation by email (owner ruling 2026-12-27); a new password is never mailed; field
names only in the audit."""
import re

import pytest

from e2e_helpers import USER_PW, google_link, user_session
from smsgw import totp
from smsgw.mail import FakeMailer

from .conftest import Env
from .test_google_links import g, link, require  # noqa: F401  (the Google sign-in fixture)

NEW_PW = "a brand new passphrase"
VERIFY_LINK = re.compile(r"https://sms\.example\.com/verify-email/([A-Za-z0-9_-]+)")


@pytest.fixture
def menv(tmp_path):
    """An Env whose outgoing email works (FakeMailer at ``menv.fm``)."""
    fm = FakeMailer()
    e = Env(tmp_path, mailer=fm)
    e.fm = fm
    e.deliver = lambda: e.ns.services.mail.deliver_due(e.clock.t)
    return e


def _uid(env, name):
    return env.account(name).id


def _put(env, uid, body, h=None):
    return env.admin.put(f"/api/v1/admin/users/{uid}/profile", headers=h or env.acsrf, json=body)


def _setpw(env, uid, new=NEW_PW, confirm=None):
    return env.admin.post(f"/api/v1/admin/users/{uid}/password", headers=env.acsrf,
                          json={"new_password": new, "confirm_password": new if confirm is None else confirm})


def _enable_totp(env, c, h):
    secret = c.post("/api/v1/account/totp/begin", headers=h).json["secret"]
    assert c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, env.clock())}).status_code == 200
    return secret


def _audit(env, action):
    return env.ns.services.audit.list(action=action)


def _google_only(env, name="gina", uid="uid-gina", role="user"):
    return env.ns.repos.accounts.create(name, role=role, status="active", google_link=google_link(uid), now=1000)


def _verified_alice(env):
    env.user("alice", email="alice@example.com")
    uid = _uid(env, "alice")
    env.ns.repos.accounts.set_email(uid, "alice@example.com", verified=True)
    return uid


# ---------------- profile ----------------
def test_admin_edits_display_name_and_username_at_once(env):
    uid = _verified_alice(env)
    r = _put(env, uid, {"display_name": "  Alice Liddell ", "username": "alice.l"})
    assert r.status_code == 200 and r.json == {"ok": True, "changed": ["display_name", "username"], "email_pending": False,
                                               "pending_email": None}
    a = env.ns.repos.accounts.get(uid)
    assert (a.display_name, a.username, a.email, a.email_verified) == ("Alice Liddell", "alice.l", "alice@example.com", True)
    (e,) = _audit(env, "admin.user.profile_update")
    assert e["detail"] == "fields=display_name,username" and e["target_id"] == uid and "Alice" not in str(e)
    d = env.admin.get(f"/api/v1/admin/users/{uid}").json["user"]
    assert d["display_name"] == "Alice Liddell" and d["username"] == "alice.l"
    assert env.admin.get("/api/v1/admin/users?q=liddell").json["total"] == 1   # the search finds display names too


def test_admin_email_change_is_verified_by_the_new_address(menv):
    uid = _verified_alice(menv)
    r = _put(menv, uid, {"email": "Alice.New@Example.com", "display_name": "Al"})
    assert r.status_code == 200 and r.json == {"ok": True, "changed": ["display_name", "email"], "email_pending": True,
                                               "pending_email": "al***@example.com"}
    a = menv.ns.repos.accounts.get(uid)
    assert (a.email, a.email_verified, a.display_name) == ("alice@example.com", True, "Al")      # the current one stays
    (e,) = _audit(menv, "admin.user.profile_update")
    assert e["detail"] == "fields=display_name,email;email=pending" and "example.com" not in str(e)
    menv.deliver()
    (mail,) = menv.fm.to("Alice.New@Example.com")
    assert "Confirm" in mail["subject"]
    assert "24 hours" in mail["text"]
    tok = VERIFY_LINK.search(mail["text"]).group(1)
    assert menv.app.test_client().post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 200
    a = menv.ns.repos.accounts.get(uid)
    assert (a.email, a.email_verified) == ("Alice.New@Example.com", True)
    menv.deliver()
    assert any("email address of your account was changed" in m["subject"] for m in menv.fm.to("alice@example.com"))


def test_one_pending_email_change_per_account(menv):
    uid = _verified_alice(menv)
    assert _put(menv, uid, {"email": "one@example.com"}).json["email_pending"] is True
    assert _put(menv, uid, {"email": "two@example.com"}).json["email_pending"] is True
    menv.deliver()
    first = VERIFY_LINK.search(menv.fm.to("one@example.com")[0]["text"]).group(1)
    assert menv.app.test_client().post("/api/v1/auth/verify-email", json={"token": first}).status_code == 400
    assert menv.ns.repos.accounts.get(uid).email == "alice@example.com"


def test_admin_email_change_needs_outgoing_email(env):
    uid = _verified_alice(env)
    r = _put(env, uid, {"email": "new@example.com", "display_name": "Changed"})
    assert r.status_code == 409 and r.json["error"] == "smtp_not_configured"
    a = env.ns.repos.accounts.get(uid)
    assert a.email == "alice@example.com" and a.display_name is None              # nothing changed


def test_same_email_and_names_change_nothing(env):
    uid = _verified_alice(env)
    r = _put(env, uid, {"display_name": None, "username": "alice", "email": "ALICE@example.com"})   # no SMTP needed
    assert r.status_code == 200 and r.json["changed"] == [] and r.json["email_pending"] is False
    assert _audit(env, "admin.user.profile_update") == []
    assert _put(env, uid, {"display_name": "Al"}).json["changed"] == ["display_name"]
    assert _put(env, uid, {"display_name": ""}).json["changed"] == ["display_name"]
    assert env.ns.repos.accounts.get(uid).display_name is None


@pytest.mark.parametrize("body,code,status", [
    ({}, "nothing_to_change", 400), ({"other": 1}, "nothing_to_change", 400),
    ({"username": " "}, "invalid", 422), ({"username": "firebase:x"}, "invalid", 422), ({"username": "x" * 151}, "invalid", 422),
    ({"display_name": "a\nb"}, "invalid", 422), ({"display_name": "x" * 101}, "invalid", 422),
    ({"email": "not-an-address"}, "invalid", 422), ({"email": 5}, "invalid", 422),
    ({"email": None}, "invalid", 422), ({"email": ""}, "invalid", 422)])               # an email cannot be removed
def test_profile_validation(env, body, code, status):
    env.user("alice")
    r = _put(env, _uid(env, "alice"), body)
    assert r.status_code == status and r.json["error"] == code


def test_profile_conflicts_write_nothing(menv):
    menv.user("alice")
    menv.user("bob", email="bob@example.com")
    uid = _uid(menv, "alice")
    r = _put(menv, uid, {"username": "bob"})
    assert r.status_code == 409 and r.json["error"] == "username_taken"
    r = _put(menv, uid, {"email": "BOB@example.com", "display_name": "x"})
    assert r.status_code == 409 and r.json["error"] == "email_taken" and "bob" not in r.get_data(as_text=True).lower()
    a = menv.ns.repos.accounts.get(uid)
    assert a.username == "alice" and a.email is None and a.display_name is None             # nothing written
    assert sorted(e["detail"] for e in _audit(menv, "user.profile_update.denied")) == ["reason=email_taken", "reason=username_taken"]
    menv.deliver()
    assert menv.fm.to("bob@example.com") == []


def test_invited_account_email_is_not_changed_here(menv):
    acct = menv.ns.repos.accounts.create("ivy", role="user", status="invited", email="ivy@example.com", now=1)
    r = _put(menv, acct.id, {"email": "ivy2@example.com"})
    assert r.status_code == 409 and r.json["error"] == "invalid_state"


def test_name_notice_goes_to_the_verified_address_and_a_new_password_is_never_mailed(menv):
    uid = _verified_alice(menv)
    assert _put(menv, uid, {"username": "alice2"}).status_code == 200
    assert _setpw(menv, uid).status_code == 200
    menv.deliver()
    mails = {m["subject"]: m["text"] for m in menv.fm.to("alice@example.com")}
    assert sorted(mails) == ["[SMS Gateway] An administrator changed your account"]          # no password email, no approval link
    assert "the username of your account alice2" in mails["[SMS Gateway] An administrator changed your account"]
    assert NEW_PW not in str(menv.fm.sent)
    assert "/approve/" not in str(menv.fm.sent)


# ---------------- who may be edited ----------------
EDIT_CALLS = [
    ("PUT", "/profile", {"display_name": "x"}), ("POST", "/password", {"new_password": NEW_PW, "confirm_password": NEW_PW}),
    ("DELETE", "/totp", None), ("GET", "/google", None), ("DELETE", "/google/" + "l" * 32, None)]


@pytest.mark.parametrize("method,suffix,body", EDIT_CALLS)
def test_never_yourself_and_unknown_ids(env, method, suffix, body):
    for uid, status, code in ((_uid(env, "boss"), 400, "cannot_modify_self"), ("n" * 32, 404, "not_found")):
        r = env.admin.open(f"/api/v1/admin/users/{uid}{suffix}", method=method, headers=env.acsrf, json=body)
        assert (r.status_code, r.json["error"]) == (status, code), (uid, suffix)
    assert env.account("boss").display_name is None


def test_another_administrator_can_be_edited(env):
    c2 = env.app.test_client()
    h2 = user_session(c2, "boss2", role="admin")
    _enable_totp(env, c2, h2)
    uid = _uid(env, "boss2")
    assert _put(env, uid, {"display_name": "Second Admin", "username": "boss-two"}).status_code == 200
    assert env.account("boss-two").role == "admin" and env.account("boss-two").display_name == "Second Admin"
    assert env.admin.delete(f"/api/v1/admin/users/{uid}/totp", headers=env.acsrf).status_code == 200
    assert _setpw(env, uid).status_code == 200
    r = env.app.test_client().post("/api/v1/auth/login", json={"username": "boss-two", "password": NEW_PW})
    assert r.status_code == 200 and r.json["account"]["role"] == "admin"
    assert env.admin.get(f"/api/v1/admin/users/{uid}/google").json["links"] == []


def test_the_last_way_in_of_an_administrator_is_kept(g):
    acct = _google_only(g, "gadmin", "uid-gadmin", role="admin")
    (row,) = g.ns.repos.google_links.list_for_account(acct.id)
    r = g.admin.delete(f"/api/v1/admin/users/{acct.id}/google/{row.id}", headers=g.acsrf)
    assert r.status_code == 409 and r.json["error"] == "last_sign_in_method"
    assert len(g.ns.repos.google_links.list_for_account(acct.id)) == 1
    assert require(g).status_code == 200                          # administrators keep a password fallback under the policy
    assert _setpw(g, acct.id).status_code == 200


@pytest.mark.parametrize("method,suffix,body", EDIT_CALLS)
def test_a_user_cannot_call_the_admin_edit_routes(env, method, suffix, body):
    c, h = env.user("alice")
    env.user("bob")
    for uid in (_uid(env, "bob"), _uid(env, "alice")):
        r = c.open(f"/api/v1/admin/users/{uid}{suffix}", method=method, headers=h, json=body)
        assert r.status_code == 403 and r.json["error"] in ("admin only", "admin_only")
    assert env.account("bob").display_name is None


@pytest.mark.parametrize("method,suffix,body", [x for x in EDIT_CALLS if x[0] != "GET"])
def test_admin_edits_need_the_csrf_header(env, method, suffix, body):
    env.user("alice")
    r = env.admin.open(f"/api/v1/admin/users/{_uid(env, 'alice')}{suffix}", method=method, json=body)
    assert r.status_code == 403 and "CSRF" in r.get_data(as_text=True)


def test_admin_edits_are_rate_limited(env):
    env.user("alice")
    uid = _uid(env, "alice")
    codes = [_put(env, uid, {"display_name": f"n{i}"}).status_code for i in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429


# ---------------- password ----------------
def test_admin_sets_a_password_signs_out_and_unlocks(env):
    c, h = env.user("alice")
    uid = _uid(env, "alice")
    for _ in range(5):
        env.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": "wrong password!"})
    assert env.account("alice").locked_until is not None
    assert _setpw(env, uid).json == {"ok": True}
    assert c.get("/api/v1/account/security").status_code == 401             # her browser was signed out
    a = env.account("alice")
    assert a.failed_logins == 0 and a.locked_until is None
    assert env.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": NEW_PW}).status_code == 200
    assert env.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": USER_PW}).status_code == 401
    (e,) = _audit(env, "admin.user.password_set")
    assert e["detail"] is None and e["target_id"] == uid


@pytest.mark.parametrize("new,confirm,code", [("short", "short", "invalid_password"), (NEW_PW, NEW_PW + "x", "password_mismatch")])
def test_admin_password_rules(env, new, confirm, code):
    env.user("alice")
    r = _setpw(env, _uid(env, "alice"), new, confirm)
    assert r.status_code == 422 and r.json["error"] == code
    r = env.admin.post(f"/api/v1/admin/users/{_uid(env, 'alice')}/password", headers=env.acsrf, json={"new_password": NEW_PW})
    assert r.status_code == 422 and r.json["error"] == "password_mismatch"          # the confirmation is required


def test_admin_password_sends_no_email(menv):
    uid = _verified_alice(menv)
    assert _setpw(menv, uid).json == {"ok": True}
    menv.deliver()
    assert menv.fm.to("alice@example.com") == []


def test_invited_account_gets_its_password_from_the_invitation(env):
    acct = env.ns.repos.accounts.create("ivy", role="user", status="invited", email="ivy@example.com", now=1)
    r = _setpw(env, acct.id)
    assert r.status_code == 409 and r.json["error"] == "invalid_state"


def test_google_only_account_may_get_a_password_unless_google_is_required(g):
    acct = _google_only(g)
    assert _setpw(g, acct.id).status_code == 200                           # a local fallback
    assert g.app.test_client().post("/api/v1/auth/login", json={"username": "gina", "password": NEW_PW}).status_code == 200
    other = _google_only(g, "gus", "uid-gus")
    assert require(g).status_code == 200
    r = _setpw(g, other.id)
    assert r.status_code == 409 and r.json["error"] == "no_local_password"
    assert g.ns.repos.accounts.get(other.id).password_hash is None


# ---------------- two-factor ----------------
def test_admin_resets_two_factor(env):
    c, h = env.user("alice")
    _enable_totp(env, c, h)
    uid = _uid(env, "alice")
    assert env.admin.delete(f"/api/v1/admin/users/{uid}/totp", headers=env.acsrf).json == {"ok": True}
    a = env.account("alice")
    assert a.totp_enabled is False and a.totp_secret_enc is None and a.recovery_hashes is None
    assert c.get("/api/v1/account/security").status_code == 401             # sessions revoked
    assert _audit(env, "admin.user.totp_reset")
    r = env.admin.delete(f"/api/v1/admin/users/{uid}/totp", headers=env.acsrf)
    assert r.status_code == 409 and r.json["error"] == "not_enabled"
    assert env.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": USER_PW}).json.get("csrf_token")


# ---------------- Google accounts ----------------
def test_admin_lists_and_unlinks_a_users_google_accounts(g):
    c, h = g.user("alice", email="alice@example.com")
    lid = link(c, h, "g-alice").json["id"]
    uid = _uid(g, "alice")
    r = g.admin.get(f"/api/v1/admin/users/{uid}/google")
    assert r.status_code == 200 and r.json["limit"] == 5 and r.json["required"] is False
    assert [(x["id"], x["email"], x["via"]) for x in r.json["links"]] == [(lid, "alice.g@gmail.com", "profile")]
    assert g.admin.delete(f"/api/v1/admin/users/{uid}/google/{lid}", headers=g.acsrf).json == {"ok": True}
    assert g.admin.get(f"/api/v1/admin/users/{uid}/google").json["links"] == []
    (e,) = _audit(g, "admin.user.google_unlink")
    assert e["detail"] is None and "gmail" not in str(e)
    assert g.admin.delete(f"/api/v1/admin/users/{uid}/google/{lid}", headers=g.acsrf).status_code == 404


def test_admin_cannot_unlink_another_accounts_link_through_this_user(g):
    c, h = g.user("alice")
    lid = link(c, h, "g-alice").json["id"]
    g.user("bob")
    r = g.admin.delete(f"/api/v1/admin/users/{_uid(g, 'bob')}/google/{lid}", headers=g.acsrf)
    assert r.status_code == 404
    assert len(g.ns.repos.google_links.list_for_account(_uid(g, "alice"))) == 1


def test_admin_unlink_keeps_the_last_way_in(g):
    acct = _google_only(g)
    (row,) = g.ns.repos.google_links.list_for_account(acct.id)
    r = g.admin.delete(f"/api/v1/admin/users/{acct.id}/google/{row.id}", headers=g.acsrf)
    assert r.status_code == 409 and r.json["error"] == "last_sign_in_method"
    c, h = g.user("alice", email="alice@example.com")                       # has a password and an email address ...
    lid = link(c, h, "g-alice").json["id"]
    assert require(g).status_code == 200                                    # ... but Google sign-in is required now
    r = g.admin.delete(f"/api/v1/admin/users/{_uid(g, 'alice')}/google/{lid}", headers=g.acsrf)
    assert r.status_code == 409 and r.json["error"] == "last_sign_in_method"
    assert _audit(g, "user.google_unlink.denied")


def test_admin_unlink_of_the_last_google_account_needs_a_password_and_an_email(g):
    c, h = g.user("alice")                                                  # a password but no email address
    lid = link(c, h, "g-alice").json["id"]
    uid = _uid(g, "alice")
    r = g.admin.delete(f"/api/v1/admin/users/{uid}/google/{lid}", headers=g.acsrf)
    assert r.status_code == 409 and r.json["error"] == "needs_credentials"
    assert len(g.ns.repos.google_links.list_for_account(uid)) == 1
    g.ns.repos.accounts.set_email(uid, "alice@example.com", verified=True)
    assert g.admin.delete(f"/api/v1/admin/users/{uid}/google/{lid}", headers=g.acsrf).json == {"ok": True}


def test_admin_detail_never_shows_user_data(env):
    c, h, dev = env.user_with_device("alice")
    uid = _uid(env, "alice")
    for path in (f"/api/v1/admin/users/{uid}", f"/api/v1/admin/users/{uid}/google"):
        body = env.admin.get(path).get_data(as_text=True)
        for secret in ("+614", "webhook", "token_hash", "password_hash", "fcm-1"):
            assert secret not in body, (path, secret)
