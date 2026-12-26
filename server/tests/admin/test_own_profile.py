"""PUT /api/v1/account/profile: any signed-in account (administrators included) edits its OWN display name and username. A rename
needs the current password when the account has one, plus a code when two-factor is on; a Google-only account renames with its
live session (and CSRF) alone."""
import pytest

from e2e_helpers import USER_PW, google_link
from smsgw import totp

P = "/api/v1/account/profile"


def _put(c, h, body):
    return c.put(P, headers=h, json=body)


def test_display_name_needs_no_password(env):
    c, h = env.user("alice")
    r = _put(c, h, {"display_name": "  Alice L. "})
    assert r.status_code == 200 and r.json == {"ok": True, "changed": ["display_name"], "username": "alice",
                                               "display_name": "Alice L."}
    (e,) = env.ns.services.audit.list(action="account.profile.update")
    assert e["detail"] == "fields=display_name" and "Alice" not in str(e)
    assert _put(c, h, {"display_name": None}).json["display_name"] is None


def test_rename_needs_the_current_password(env):
    c, h = env.user("alice")
    r = _put(c, h, {"username": "alice2"})
    assert r.status_code == 403 and r.json["error"] == "invalid_credentials"
    r = _put(c, h, {"username": "alice2", "password": "wrong one!"})
    assert r.status_code == 403 and env.account("alice").failed_logins == 2      # both counted in the login lockout
    r = _put(c, h, {"username": " alice2 ", "password": USER_PW, "display_name": "A"})
    assert r.status_code == 200 and r.json["changed"] == ["display_name", "username"] and r.json["username"] == "alice2"
    a = env.account("alice2")
    assert a is not None and a.failed_logins == 0 and env.account("alice") is None
    assert c.get("/api/v1/account/security").status_code == 200             # still signed in
    assert env.app.test_client().post("/api/v1/auth/login", json={"username": "alice2", "password": USER_PW}).status_code == 200


def test_same_username_is_no_rename(env):
    c, h = env.user("alice")
    r = _put(c, h, {"username": "alice"})                                   # no password needed: nothing changes
    assert r.status_code == 200 and r.json["changed"] == []
    assert env.ns.services.audit.list(action="account.profile.update") == []


def test_rename_with_two_factor_needs_a_code(env):
    c, h = env.user("alice")
    secret = c.post("/api/v1/account/totp/begin", headers=h).json["secret"]
    assert c.post("/api/v1/account/totp/confirm", headers=h, json={"code": totp.code_at(secret, env.clock())}).status_code == 200
    assert _put(c, h, {"username": "al", "password": USER_PW}).status_code == 403
    env.clock.t += 30
    r = _put(c, h, {"username": "al", "password": USER_PW, "code": totp.code_at(secret, env.clock())})
    assert r.status_code == 200 and env.account("al") is not None


@pytest.mark.parametrize("body,status,code", [
    ({}, 400, "nothing_to_change"), ({"username": ""}, 422, "invalid"), ({"username": "firebase:me"}, 422, "invalid"),
    ({"display_name": "x" * 101}, 422, "invalid"), ({"display_name": "a\u202eb"}, 422, "invalid"), ({"display_name": 3}, 422, "invalid")])
def test_validation(env, body, status, code):
    c, h = env.user("alice")
    r = _put(c, h, dict(body, password=USER_PW))
    assert r.status_code == status and r.json["error"] == code


def test_username_taken(env):
    env.user("bob")
    c, h = env.user("alice")
    r = _put(c, h, {"username": "bob", "password": USER_PW})
    assert r.status_code == 409 and r.json == {"error": "username_taken"}
    assert env.account("alice") is not None


def test_google_only_account_renames_without_a_password(env):
    acct = env.ns.repos.accounts.create("firebase:uid-gina", role="user", status="active",
                                        google_link=google_link("uid-gina"), now=1000)
    c = env.app.test_client()
    with c.session_transaction() as s:
        s["account_id"], s["epoch"], s["csrf"] = acct.id, acct.session_epoch, "x" * 43
    h = {"X-CSRF-Token": "x" * 43}
    assert c.put(P, json={"username": "gina"}).status_code == 403          # CSRF still required
    r = _put(c, h, {"username": "gina", "display_name": "Gina"})
    assert r.status_code == 200 and r.json["username"] == "gina"
    assert env.ns.repos.accounts.get(acct.id).username == "gina"


def test_admin_renames_own_account(env):
    r = _put(env.admin, env.acsrf, {"username": "chief", "password": "correct horse battery", "display_name": "The Boss"})
    assert r.status_code == 200 and env.account("chief").role == "admin" and env.account("chief").display_name == "The Boss"


def test_needs_a_session(env):
    env.user("alice")
    assert env.app.test_client().put(P, json={"display_name": "x"}).status_code == 401
    raw, _ = env.ns.services.tokens.issue_token_ex(env.account("alice").id, {"send", "read"}, None, "k")
    r = env.app.test_client().put(P, json={"display_name": "x"}, headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code in (401, 403) and env.account("alice").display_name is None


def test_rate_limited(env):
    c, h = env.user("alice")
    codes = [_put(c, h, {"display_name": f"n{i}"}).status_code for i in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429
