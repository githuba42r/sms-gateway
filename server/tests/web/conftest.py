import pytest

from e2e_helpers import admin_session, make_app
from jobs.conftest import Clock

PW = "correct horse battery"


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def env(tmp_path, clock):
    """(app, client, csrf headers) with a logged-in admin and a fake FCM transport."""
    app, fcm, hook = make_app(tmp_path, clock, settings={"signup_requires_approval": False})
    c = app.test_client()
    return app, c, admin_session(c)


@pytest.fixture
def user_client(env):
    """A second, non-admin account logged in on its own client: (client, csrf)."""
    app, _, _ = env
    c = app.test_client()
    assert c.post("/api/v1/auth/signup", json={"username": "normal", "email": "normal@example.com", "password": PW}).status_code == 201
    r = c.post("/api/v1/auth/login", json={"username": "normal", "password": PW})
    assert r.status_code == 200, r.json
    return c, {"X-CSRF-Token": r.json["csrf_token"]}
