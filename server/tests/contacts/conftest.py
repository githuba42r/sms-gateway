import os

import pytest

from e2e_helpers import admin_session, make_app, pair_device, user_session
from jobs.conftest import Clock


def page(contacts, sync_id="sync-00000001", seq=0, final=True):
    return {"sync_id": sync_id, "seq": seq, "final": final, "contacts": contacts}


def c(cid, name, *numbers):
    return {"id": cid, "name": name,
            "numbers": [{"number": n, "label": "mobile"} if isinstance(n, str) else n for n in numbers]}


class World:
    """An app with a user (``alice``) owning one paired device, plus helpers for more users/devices."""

    def __init__(self, tmp_path, **kw):
        self.clock = Clock()
        extra = {}
        url = os.environ.get("TEST_DATABASE_URL")
        if url:          # run the API tests against PostgreSQL / MariaDB too
            from conftest import _reset
            from smsgw.db.engine import make_engine
            eng = make_engine(url)
            _reset(eng)
            eng.dispose()
            extra["database_url"] = url
        self.app, self.fcm, self.hook = make_app(tmp_path, self.clock,
                                                 settings={"signup_requires_approval": False, **extra, **kw.pop("settings", {})})
        self.ns = self.app.extensions["smsgw"]
        self.admin = self.app.test_client()
        self.acsrf = admin_session(self.admin)
        self.client = self.app.test_client()
        self.csrf = user_session(self.client, "alice")
        self.dev = pair_device(self.client, self.csrf, self.clock, name="Pixel")
        self.acct = self.ns.repos.accounts.by_username("alice")

    def more_device(self, name="Tablet", fcm_token="fcm-2", **kw):
        return pair_device(self.client, self.csrf, self.clock, name=name, fcm_token=fcm_token, **kw)

    def other_user(self, name="bob"):
        cl = self.app.test_client()
        csrf = user_session(cl, name)
        return cl, csrf, pair_device(cl, csrf, self.clock, name=name + "-phone", fcm_token="fcm-" + name)

    def upload(self, contacts, dev=None, **kw):
        r = (dev or self.dev).post("/api/v1/device/contacts", page(contacts, **kw))
        return r

    def get(self, path="/api/v1/contacts", **kw):
        return self.client.get(path, **kw)

    def token(self, scopes, device_id=None, client=None, csrf=None):
        r = (client or self.client).post("/api/v1/tokens", headers=csrf or self.csrf,
                                         json={"scopes": scopes, "device_id": device_id, "label": "t"})
        assert r.status_code == 201, r.json
        return {"Authorization": "Bearer " + r.json["token"]}


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


SAMPLE = [c("1", "Zoë Müller", "0412 345 678"), c("2", "Anna Nguyen", "+61 2 9374 4000"),
          c("3", "Bob Brown", "0498 765 432", "12345")]
