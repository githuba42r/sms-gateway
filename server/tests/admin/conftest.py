import pytest

from e2e_helpers import DeviceClient, admin_session, make_app, pair_device, user_session
from jobs.conftest import Clock


class Env:
    """An app with a logged-in admin (``admin``/``acsrf``) and helpers to make separate ``user`` accounts."""

    def __init__(self, tmp_path, **kw):
        self.clock = Clock()
        self.app, self.fcm, self.hook = make_app(tmp_path, self.clock, settings={"signup_requires_approval": False}, **kw)
        self.ns = self.app.extensions["smsgw"]
        self.admin = self.app.test_client()
        self.acsrf = admin_session(self.admin)

    def user(self, name="alice", **kw):
        c = self.app.test_client()
        return c, user_session(c, name, **kw)

    def user_with_device(self, name="alice", dev_name="Pixel"):
        c, csrf = self.user(name)
        dev = pair_device(c, csrf, self.clock, name=dev_name)
        assert dev.post("/api/v1/device/heartbeat", {"battery": 80}).status_code == 200      # online
        assert c.put("/api/v1/account/default-device", json={"device_id": dev.device_id}, headers=csrf).status_code == 200
        return c, csrf, dev

    def account(self, name):
        return self.ns.repos.accounts.by_username(name)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)
