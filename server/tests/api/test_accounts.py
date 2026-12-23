import pytest

from smsgw.identity import FirebaseIdentity, LocalIdentity, hash_password, verify_password
from smsgw.tokens import TokenService


def test_password_hash_is_self_describing_and_verifies():
    h = hash_password("correct horse")
    assert h.startswith("pbkdf2_sha256$")
    assert int(h.split("$")[1]) >= 600_000
    assert verify_password("correct horse", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "garbage")


def test_pending_account_cannot_login_until_approved(services):
    acct = services.accounts.signup("bob", "password123")
    assert acct.status == "pending"
    assert services.local.authenticate({"username": "bob", "password": "password123"}) is None
    services.accounts.approve(acct.id)
    got = services.local.authenticate({"username": "bob", "password": "password123"})
    assert got is not None and got.id == acct.id


def test_lockout_after_five_failures(services, clock):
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
    ts = TokenService(repos.tokens, now=clock)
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


def test_firebase_identity_rejects_wrong_audience(repos):
    def verifier(token, request, audience):
        claims = {"aud": "other-project", "user_id": "u1"}
        if audience != claims["aud"]:
            raise ValueError("Token has wrong audience")
        return claims
    fb = FirebaseIdentity("my-project", repos.accounts, signup_enabled=True, verifier=verifier)
    assert fb.authenticate({"id_token": "t"}) is None


def test_firebase_identity_maps_uid_and_autocreates(repos):
    calls = []

    def verifier(token, request, audience):
        calls.append(audience)
        return {"aud": audience, "user_id": "uid-9"} if token == "good" else (_ for _ in ()).throw(ValueError("bad"))
    fb = FirebaseIdentity("p", repos.accounts, signup_enabled=True, verifier=verifier)
    a = fb.authenticate({"id_token": "good"})
    assert a.external_id == "uid-9" and a.status == "active" and a.role == "user"
    assert fb.authenticate({"id_token": "good"}).id == a.id
    assert fb.authenticate({"id_token": "bad"}) is None
    assert fb.authenticate({}) is None
    assert calls[0] == "p"


def test_firebase_unknown_user_rejected_when_signup_disabled(repos):
    fb = FirebaseIdentity("p", repos.accounts, signup_enabled=False,
                          verifier=lambda t, r, audience: {"aud": audience, "user_id": "new"})
    assert fb.authenticate({"id_token": "x"}) is None
    assert repos.accounts.count() == 0
