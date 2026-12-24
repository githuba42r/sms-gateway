"""Task 49: GET /api/v1/device/account returns the paired device's own owner (id, email, username, display)."""
import json

import pytest

from contacts.conftest import World

P = "/api/v1/device/account"


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_returns_own_owner_unmasked(tmp_path):
    from e2e_helpers import pair_device, user_session
    w = World(tmp_path)
    cl = w.app.test_client()
    csrf = user_session(cl, "carol", email="Carol@Example.com")
    d = pair_device(cl, csrf, w.clock)
    r = d.get(P)
    assert r.status_code == 200
    acct = w.ns.repos.accounts.by_username("carol")
    assert r.json == {"account_id": acct.id, "email": acct.email, "username": "carol", "display": "ca…@Example.com"} \
        or r.json["email"] == "Carol@Example.com"
    assert set(r.json) == {"account_id", "email", "username", "display"}
    assert r.json["account_id"] == acct.id and r.json["username"] == "carol"
    assert r.headers["Cache-Control"] == "no-store"


def test_null_email(w):
    r = w.dev.get(P)
    assert r.status_code == 200 and r.json["email"] is None and r.json["username"] == "alice"
    assert r.json["display"] == "al…"


def test_no_secrets_no_role(w):
    body = w.dev.get(P).get_data(as_text=True)
    acct = w.ns.repos.accounts.get(w.acct.id)
    for forbidden in ("password", "totp", "role", "hash", "recovery", acct.password_hash or "zzz"):
        assert forbidden not in body.lower() or forbidden == "zzz"
    assert "admin" not in body and set(json.loads(body)) == {"account_id", "email", "username", "display"}


def test_other_accounts_never_exposed(w):
    _, _, bob = w.other_user()
    assert w.dev.get(P).json["username"] == "alice"
    assert bob.get(P).json["username"] == "bob"


def test_admin_cannot_own_devices(w):
    admin = w.ns.repos.accounts.by_username("boss")
    assert admin.role == "admin"
    r = w.admin.post("/api/v1/devices/pair", headers=w.acsrf)
    assert r.status_code in (401, 403)


def test_unknown_device(w):
    w.ns.repos.devices.delete(w.dev.device_id)
    r = w.dev.get(P)
    assert r.status_code == 401 and r.json == {"error": "device_unknown"}


def test_disabled_owner_and_blocked(w):
    w.ns.repos.devices.update_status(w.dev.device_id, "blocked")
    assert w.dev.get(P).status_code == 401
    w.ns.repos.devices.update_status(w.dev.device_id, "active")
    assert w.dev.get(P).status_code == 200
    w.ns.repos.accounts.set_status(w.acct.id, "disabled")
    r = w.dev.get(P)
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}


def test_unsigned_is_401(w):
    assert w.app.test_client().get(P).status_code == 401
