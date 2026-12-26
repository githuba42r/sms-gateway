"""Shared helpers for app-level tests: fake FCM / webhook transports and a signing device."""
import hashlib
import json
from pathlib import Path

from smsgw.app import create_app
from smsgw.config import Settings

from jobs.conftest import DevKey

SA = {"type": "service_account", "project_id": "proj-1", "private_key": "x",
      "client_email": "a@b.iam"}
PUBLIC_IP = "93.184.216.34"


class FakeFcm:
    def __init__(self):
        self.calls = []        # (url, headers, body)
        self.status = 200

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, body))
        return self.status, {}

    def data(self, i=-1):
        return self.calls[i][2]["message"]["data"]


class FakeHook:
    def __init__(self):
        self.calls = []
        self.result = (200, "ok")

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(headers), body, timeout))
        return self.result


def google_link(uid, via="signup", ts=1):
    """A Google link row for ``AccountRepo.create(..., google_link=...)`` (no email recorded)."""
    from smsgw.db.repos import GoogleLink
    return GoogleLink(id=hashlib.sha256(uid.encode()).hexdigest()[:32], account_id="", uid=uid, via=via, linked_ts=ts)


def resolver(host, port, *a, **kw):
    import socket
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port or 0))]


def make_settings(tmp_path, **kw):
    sa = tmp_path / "sa.json"
    sa.write_text(json.dumps(SA))
    base = dict(public_url="https://sms.example.com", master_key_file=tmp_path / "keys" / "master.key",
                server_key_file=tmp_path / "keys" / "server.pem", fcm_service_account=sa,
                database_url=f"sqlite:///{tmp_path / 'app.db'}", signup_enabled=True)
    base.update(kw)
    return Settings(**base)


def make_app(tmp_path, clock, fcm=None, hook=None, **kw):
    fcm = fcm or FakeFcm()
    hook = hook or FakeHook()
    app = create_app(make_settings(tmp_path, **kw.pop("settings", {})), fcm_transport=fcm, clock=clock,
                     fcm_token_source_factory=lambda info: (lambda: "tok"),
                     webhook_transport=hook, webhook_resolver=resolver, pbkdf2_iterations=1000, **kw)
    return app, fcm, hook


DEFAULT_NUMBER = "+61400000009"


def default_number(client, proof):
    """The SIM number a test phone reports by default. Task 74b: a number is registered on ONE account, so the first account
    that pairs a default phone in an app gets ``+61400000009`` (what most tests expect) and every other account its own
    ``+614990000NN``; phones of one account share their account's number."""
    from smsgw.pairing import sha256_hex
    ns = client.application.extensions["smsgw"]
    pt = ns.repos.pairing.by_hash(sha256_hex(proof)) or ns.repos.pairing.by_code(ns.services.pairing._code_hash(proof))
    if pt is None:
        return DEFAULT_NUMBER
    nums = client.application.config.setdefault("TEST_DEFAULT_NUMBERS", {})
    if pt.account_id not in nums:
        nums[pt.account_id] = DEFAULT_NUMBER if not nums else f"+61499{len(nums):06d}"
    return nums[pt.account_id]


class DeviceClient:
    """Signs requests the way the Android app will."""

    def __init__(self, client, clock):
        self.c, self.clock, self.key = client, clock, DevKey()
        self.auth = None
        self.device_id = None
        self.push_key = None

    def register(self, proof, fcm_token="fcm-1", name="Pixel", sims=None, pk=None):
        fcm_token = fcm_token.ljust(20, "0")      # the server checks the FCM token alphabet and 20..4096 length
        body = {"token": proof, "fcm_token": fcm_token, "name": name,
                "device_pubkey": self.key.pem(), "signature": self.key.sign(f"{fcm_token}|{proof}".encode()),
                "sims": sims if sims is not None else [{"subscription_id": 1, "number": default_number(self.c, proof),
                                                       "label": "Main"}]}
        r = self.c.post("/api/v1/device/register", json=body)
        if r.status_code == 201:
            self.auth, self.device_id = r.json["device_auth"], r.json["device_id"]
            import base64
            self.push_key = base64.b64decode(r.json["push_key_b64"])
        return r

    def headers(self, method, path, body=b""):
        ts = str(int(self.clock.t))
        msg = f"{method}|{path}|{hashlib.sha256(body).hexdigest()}|{ts}".encode()
        return {"Authorization": f"Bearer {self.auth}", "X-Device-Timestamp": ts,
                "X-Device-Signature": self.key.sign(msg), "Content-Type": "application/json"}

    def post(self, path, payload=None):
        body = json.dumps(payload if payload is not None else {}).encode()
        return self.c.post(path, data=body, headers=self.headers("POST", path, body))

    def get(self, path):
        return self.c.get(path, headers=self.headers("GET", path))


def admin_session(client, username="boss", password="correct horse battery"):
    assert client.post("/setup", json={"username": username, "password": password}).status_code == 201
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.json
    return {"X-CSRF-Token": r.json["csrf_token"]}


USER_PW = "correct horse battery"


def user_session(client, username="alice", password=USER_PW, role="user", email=None):
    """Creates an ACTIVE account directly (admins may not use user features, so tests that pair devices, send
    messages or manage webhooks/tokens log in as a ``user`` instead) and logs it in on ``client``.
    Returns the CSRF headers."""
    from smsgw.identity import hash_password
    app = client.application
    repos = app.extensions["smsgw"].repos
    if not app.extensions["smsgw"].services.accounts.has_admin():
        # first run is gated on /setup (no login before an administrator exists): make one without a password
        repos.accounts.create("sysadmin", role="admin", status="active", now=1000)
    repos.accounts.create(username, role=role, status="active", password_hash=hash_password(password, 1000),
                          now=1000, email=email)
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.json
    return {"X-CSRF-Token": r.json["csrf_token"]}


def pair_device(client, csrf, clock, name="Pixel", **kw):
    """Pairs a new signing device to the account logged in on ``client``; returns the registered DeviceClient."""
    r = client.post("/api/v1/devices/pair", headers=csrf)
    assert r.status_code == 200, r.json
    dev = DeviceClient(client.application.test_client(), clock)
    assert dev.register(json.loads(r.json["payload_json"])["token"], name=name, **kw).status_code == 201
    return dev
