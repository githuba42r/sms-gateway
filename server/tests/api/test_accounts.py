import pytest

from smsgw.identity import (PBKDF2_ITERATIONS, AccountService, FirebaseIdentity, LastAdmin,
                            SetupRequired, hash_password, verify_password)
from smsgw.tokens import TokenService


def test_password_hash_is_self_describing_and_verifies():
    assert PBKDF2_ITERATIONS >= 600_000
    h = hash_password("correct horse", 1000)
    assert h.startswith("pbkdf2_sha256$")
    assert int(h.split("$")[1]) == 1000
    assert verify_password("correct horse", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "garbage")


def _admin(services):
    return services.accounts.create_first_admin("root", "password123")


def test_pending_account_cannot_login_until_approved(services):
    _admin(services)
    acct = services.accounts.signup("bob", "password123")
    assert acct.status == "pending"
    assert services.local.authenticate({"username": "bob", "password": "password123"}) is None
    services.accounts.approve(acct.id)
    got = services.local.authenticate({"username": "bob", "password": "password123"})
    assert got is not None and got.id == acct.id


def test_lockout_after_five_failures(services, clock):
    _admin(services)
    a = services.accounts.signup("carol", "password123")
    services.accounts.approve(a.id)
    for _ in range(5):
        assert services.local.authenticate({"username": "carol", "password": "nope"}) is None
    # correct password now rejected while locked
    assert services.local.authenticate({"username": "carol", "password": "password123"}) is None
    clock.t += 14 * 60
    assert services.local.authenticate({"username": "carol", "password": "password123"}) is None
    clock.t += 2 * 60
    assert services.local.authenticate({"username": "carol", "password": "password123"}) is not None
    assert services.repos.accounts.get(a.id).failed_logins == 0


def test_unknown_user_returns_none(services):
    assert services.local.authenticate({"username": "ghost", "password": "x"}) is None


def test_token_scope_and_device_restriction(repos, account, device, clock):
    ts = TokenService(repos.tokens, repos.devices, now=clock)
    raw = ts.issue_token(account.id, {"send"}, "dev1", "ci")
    assert raw.startswith("smsgw_") and len(raw) >= 6 + 43
    stored = repos.tokens.list_for_account(account.id)[0]
    assert stored.token_hash != raw and len(stored.token_hash) == 64
    tok = ts.verify_token(raw)
    assert tok is not None and tok.account_id == account.id
    assert ts.allows(tok, "send", "dev1")
    assert not ts.allows(tok, "read", "dev1")
    assert not ts.allows(tok, "send", "dev2")
    assert ts.verify_token("smsgw_bogus") is None
    with pytest.raises(ValueError):
        ts.issue_token(account.id, {"admin"}, None, "bad")
    with pytest.raises(ValueError):
        ts.issue_token(account.id, set(), None, "bad")
    repos.tokens.revoke(tok.id)
    assert ts.verify_token(raw) is None


def test_issue_token_checks_device_ownership(repos, account, device, clock):
    other = repos.accounts.create("mallory", status="active", now=1)
    ts = TokenService(repos.tokens, repos.devices, now=clock)
    with pytest.raises(ValueError):
        ts.issue_token(other.id, {"send"}, device.id, "steal")
    with pytest.raises(ValueError):
        ts.issue_token(account.id, {"send"}, "nonexistent", "x")
    assert ts.issue_token(account.id, {"send"}, device.id, "ok")


def test_firebase_identity_rejects_wrong_audience(repos):
    def verifier(token, request, audience):
        claims = {"aud": "other-project", "user_id": "u1"}
        if audience != claims["aud"]:
            raise ValueError("Token has wrong audience")
        return claims
    fb = FirebaseIdentity("my-project", repos.accounts, signup_enabled=True, requires_approval=False,
                          verifier=verifier)
    assert fb.authenticate({"id_token": "t"}) is None


def _first_admin(repos):
    """Google sign-in only works once /setup has made the first administrator (Task 23)."""
    repos.accounts.create("root", role="admin", status="active", now=1)


def test_firebase_identity_maps_uid_and_autocreates(repos):
    _first_admin(repos)
    calls = []

    def verifier(token, request, audience):
        calls.append(audience)
        return {"aud": audience, "user_id": "uid-9"} if token == "good" else (_ for _ in ()).throw(ValueError("bad"))
    fb = FirebaseIdentity("p", repos.accounts, signup_enabled=True, requires_approval=False,
                          verifier=verifier)
    a = fb.authenticate({"id_token": "good"})
    assert a.external_id == "uid-9" and a.status == "active" and a.role == "user"
    assert fb.authenticate({"id_token": "good"}).id == a.id
    assert fb.authenticate({"id_token": "bad"}) is None
    assert fb.authenticate({}) is None
    assert calls[0] == "p"


def test_firebase_never_creates_the_first_account(repos):
    fb = FirebaseIdentity("p", repos.accounts, signup_enabled=True, requires_approval=False,
                          verifier=lambda t, r, audience: {"aud": audience, "user_id": "u"})
    assert fb.check({"id_token": "x"}) == (None, "setup_required")
    assert repos.accounts.count() == 0


def test_firebase_unknown_user_rejected_when_signup_disabled(repos):
    _first_admin(repos)
    fb = FirebaseIdentity("p", repos.accounts, signup_enabled=False,
                          verifier=lambda t, r, audience: {"aud": audience, "user_id": "new"})
    assert fb.authenticate({"id_token": "x"}) is None
    assert repos.accounts.count() == 1


def _fb(repos, **kw):
    return FirebaseIdentity("p", repos.accounts, verifier=lambda t, r, audience: {"aud": audience, "user_id": "u1"}, **kw)


def test_firebase_pending_until_approved(repos):
    _first_admin(repos)
    fb = _fb(repos, signup_enabled=True, requires_approval=True)
    assert fb.check({"id_token": "x"}) == (None, "pending_approval")
    a = repos.accounts.by_external_id("u1")
    assert a.status == "pending"
    assert fb.authenticate({"id_token": "x"}) is None
    repos.accounts.set_status(a.id, "active")
    assert fb.authenticate({"id_token": "x"}).id == a.id


def test_firebase_active_when_approval_off(repos):
    _first_admin(repos)
    assert _fb(repos, signup_enabled=True, requires_approval=False).authenticate({"id_token": "x"}).status == "active"


def test_signup_status_follows_approval_flag(repos):
    _ = repos.accounts.create("root", role="admin", status="active", now=1)
    on = AccountService(repos.accounts, repos.settings, requires_approval=True, iterations=1000)
    off = AccountService(repos.accounts, repos.settings, requires_approval=False, iterations=1000)
    assert on.signup("a1", "password123").status == "pending"
    assert off.signup("a2", "password123").status == "active"


def test_signup_requires_admin(repos):
    svc = AccountService(repos.accounts, repos.settings, iterations=1000)
    with pytest.raises(SetupRequired):
        svc.signup("early", "password123")


def test_username_and_password_validation(repos):
    svc = AccountService(repos.accounts, repos.settings, iterations=1000)
    svc.create_first_admin("root", "password123")
    with pytest.raises(ValueError):
        svc.signup("firebase:abc", "password123")
    with pytest.raises(ValueError):
        svc.signup("ok", "x" * 1025)


def test_login_strips_username(services):
    _admin(services)
    assert services.local.authenticate({"username": "  root ", "password": "password123"}) is not None


def test_cannot_reject_last_admin(services):
    root = _admin(services)
    with pytest.raises(LastAdmin):
        services.accounts.reject(root.id)
    other = services.repos.accounts.create("r2", role="admin", status="active", now=1)
    assert services.accounts.reject(other.id)
    with pytest.raises(LastAdmin):
        services.accounts.reject(root.id)


def test_bootstrap_is_atomic_under_concurrency(services):
    import threading
    results, barrier = [], threading.Barrier(2)

    def go(name):
        barrier.wait()
        try:
            results.append(services.accounts.create_first_admin(name, "password123"))
        except Exception as e:  # noqa: BLE001
            results.append(e)
    ts = [threading.Thread(target=go, args=(n,)) for n in ("a", "b")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    admins = [a for a in services.repos.accounts.list_all() if a.role == "admin"]
    assert len(admins) == 1
    assert sum(1 for r in results if r is not None and not isinstance(r, Exception)) == 1
