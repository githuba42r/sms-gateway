"""Phone sign-in test world: an app with phone sign-in on, a user with a paired phone that advertises ``phone_auth``, a fake FCM
that records the thread every push was sent on, and a fake phone that opens the ``auth`` doorbell and signs decisions exactly
like the app (spec §3.2)."""
import hashlib
import json
import os
import threading

import pytest

from e2e_helpers import FakeFcm, admin_session, make_app, pair_device, USER_PW
from jobs.conftest import Clock
from smsgw.crypto.doorbell import open_doorbell
from smsgw.identity import hash_password

EMAIL = "alice@example.com"
SIM = "+61400000009"            # the SIM number DeviceClient.register reports by default


class ThreadFcm(FakeFcm):
    def __init__(self):
        super().__init__()
        self.threads = []

    def __call__(self, url, headers, body):
        self.threads.append(threading.current_thread().name)
        return super().__call__(url, headers, body)


class Phone:
    """Wraps a paired DeviceClient: reads its auth doorbells and posts decisions."""

    def __init__(self, world, dev):
        self.w, self.dev = world, dev

    def heartbeat(self, caps=("phone_auth",), **kw):
        r = self.dev.post("/api/v1/device/heartbeat", {"battery": 80, "caps": list(caps), **kw})
        assert r.status_code == 200, r.json
        return r

    def bells(self, type=None):
        out = []
        for _, _, body in self.w.fcm.calls:
            m = body["message"]
            if m["token"] != self.token:
                continue
            p = open_doorbell(self.dev.push_key, m["data"])
            if type is None or p["type"] == type:
                out.append(p)
        return out

    @property
    def token(self):
        return self.w.ns.repos.devices.get(self.dev.device_id).fcm_token

    def last_auth(self):
        self.w.wait()
        b = self.bells("auth")
        assert b, "no auth doorbell reached this phone"
        return b[-1]

    def decide(self, ring=None, decision="approve", number=None, uv=True, **over):
        ring = ring or self.last_auth()
        body = {"decision": decision, "account_id": ring["aid"], "mobile": ring["m"], "state": ring["st"],
                "chosen_number": ring["n"] if number is None and decision == "approve" else number,
                "decided_ts": int(self.w.clock.t), "uv": uv}
        body.update(over)
        return self.dev.post(f"/api/v1/device/auth/{ring['rid']}/decision", body)


class Browser:
    def __init__(self, world, client=None):
        self.w = world
        self.c = client or world.app.test_client()
        self.rid = self.secret = None
        self.number = None

    def start(self, identifier=EMAIL, client="web", **kw):
        r = self.c.post("/api/v1/auth/phone/start", json={"identifier": identifier, "client": client, **kw})
        if r.status_code == 200:
            self.rid, self.secret, self.number = r.json["request_id"], r.json["poll_secret"], r.json["number_to_match"]
        return r

    def h(self, secret=None):
        return {"X-Login-Secret": self.secret if secret is None else secret}

    def status(self, **kw):
        return self.c.get(f"/api/v1/auth/phone/{self.rid}/status", headers=self.h(**kw))

    def complete(self, body=None, **kw):
        return self.c.post(f"/api/v1/auth/phone/{self.rid}/complete", json=body or {}, headers=self.h(**kw))

    def cancel(self):
        return self.c.post(f"/api/v1/auth/phone/{self.rid}/cancel", headers=self.h())

    def resend(self):
        return self.c.post(f"/api/v1/auth/phone/{self.rid}/resend", headers=self.h())


class PhoneWorld:
    def __init__(self, tmp_path, mailer=None, **settings):
        self.clock = Clock()
        self.fcm = ThreadFcm()
        extra = {}
        url = os.environ.get("TEST_DATABASE_URL")
        if url:
            from conftest import _reset
            from smsgw.db.engine import make_engine
            eng = make_engine(url)
            _reset(eng)
            eng.dispose()
            extra["database_url"] = url
        kw = {"mailer": mailer} if mailer is not None else {}
        self.app, _, self.hook = make_app(tmp_path, self.clock, fcm=self.fcm,
                                          settings={"phone_signin_enabled": True, **extra, **settings}, **kw)
        self.ns = self.app.extensions["smsgw"]
        self.pa = self.ns.phoneauth
        self.admin = self.app.test_client()
        self.acsrf = admin_session(self.admin)
        self.user_client, self.user_csrf, self.phone = self.user("alice", EMAIL)
        self.acct = self.ns.repos.accounts.by_username("alice")

    def wait(self):
        assert self.pa.wait_idle(10)

    def user(self, name, email=None, caps=("phone_auth",), sims=None, totp=False):
        repos = self.ns.repos
        repos.accounts.create(name, role="user", status="active", password_hash=hash_password(USER_PW, 1000),
                              now=1000, email=email, email_verified=bool(email))
        c = self.app.test_client()
        r = c.post("/api/v1/auth/login", json={"username": name, "password": USER_PW})
        assert r.status_code == 200, r.json
        csrf = {"X-CSRF-Token": r.json["csrf_token"]}
        kw = {"sims": sims} if sims is not None else {}
        dev = pair_device(c, csrf, self.clock, name=name + "-phone", fcm_token="fcm-" + name, **kw)
        ph = Phone(self, dev)
        if caps is not None:
            ph.heartbeat(caps)
        return c, csrf, ph

    def second_phone(self, client, csrf, name, caps=("phone_auth",)):
        dev = pair_device(client, csrf, self.clock, name=name, fcm_token="fcm-" + name.lower())
        ph = Phone(self, dev)
        ph.heartbeat(caps)
        return ph

    def browser(self):
        return Browser(self)

    def enable_totp(self, account_name="alice"):
        from smsgw import totp
        acct = self.ns.repos.accounts.by_username(account_name)
        tf = self.ns.services.twofactor
        secret, _ = tf.begin(acct)
        codes = tf.confirm(self.ns.repos.accounts.get(acct.id), totp.code_at(secret, self.clock.t))
        assert codes
        # Task 71: turning 2FA on ends every cookie session; the account's own test browser made the change (as the
        # Account security page does), so it moves to the new session epoch like that page's browser
        c = getattr(self, "user_client", None)
        if c is not None:
            with c.session_transaction() as s:
                if s.get("account_id") == acct.id:
                    s["epoch"] = self.ns.repos.accounts.get(acct.id).session_epoch
        return secret, codes

    def audit(self, action):
        return [e for e in self.ns.repos.audit.list(limit=200) if e.action == action]


@pytest.fixture
def pw(tmp_path):
    return PhoneWorld(tmp_path)


class AllowAll:
    def allow(self, key, limit, window_s):
        return True


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def dumps(o):
    return json.dumps(o)
