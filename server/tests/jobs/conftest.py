import base64
import hashlib
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from flask import Flask

from smsgw.api.admin import Services, make_admin_blueprint
from smsgw.api.v1_client import make_client_blueprint
from smsgw.api.v1_device import make_device_blueprint
from smsgw.config import Settings
from smsgw.crypto.signing import ServerKey
from smsgw.db.repos import Device, Sim
from smsgw.fcm import FcmResult
from smsgw.jobs import JobService


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeBell:
    def __init__(self):
        self.result = FcmResult("ok")
        self.is_configured = True
        self.rings = []

    def configured(self):
        return self.is_configured

    def ring(self, device, type, push_id):
        self.rings.append((device.id, type, push_id))
        return self.result


class RecEvents:
    def __init__(self):
        self.events = []

    def on_event(self, event, payload):
        self.events.append((event, payload))


class DevKey:
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())

    def sign(self, data):
        return base64.b64encode(self.key.sign(data, ec.ECDSA(hashes.SHA256()))).decode()

    def pem(self):
        return self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


@pytest.fixture(scope="session")
def server_key(tmp_path_factory):
    return ServerKey.load_or_create(tmp_path_factory.mktemp("k") / "server.pem")


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def settings():
    return Settings(public_url="https://sms.example.com", master_key_file=Path("m"),
                    server_key_file=Path("s"), signup_enabled=True)


@pytest.fixture
def services(repos, settings, clock, server_key):
    return Services.build(repos, settings, master_key=b"k" * 32, now=clock,
                          pbkdf2_iterations=1000, server_key=server_key)


@pytest.fixture
def bell():
    return FakeBell()


@pytest.fixture
def events():
    return RecEvents()


@pytest.fixture
def jobs(repos, services, settings, bell, events, server_key, clock):
    return JobService(repos, services.crypto, settings, bell, events, server_key, clock)


@pytest.fixture
def dev(repos, account, clock):
    """Online device with two SIMs (5 is the flagged default), device-auth credentials."""
    k = DevKey()
    d = repos.devices.create(
        Device(id="dev1", account_id=account.id, name="Pixel", fcm_token="t", status="active",
               device_pubkey=k.pem(), device_auth_hash=hashlib.sha256(b"smsgwd_x").hexdigest(),
               last_heartbeat_ts=int(clock.t), heartbeat_interval_s=3600, created_ts=1000),
        [Sim("dev1", 3, label="Work"), Sim("dev1", 5, label="Home", is_default=True)])
    return d, k


@pytest.fixture
def device(dev):
    return dev[0]


@pytest.fixture
def app(services, jobs):
    a = Flask(__name__)
    a.register_blueprint(make_admin_blueprint(services))
    a.register_blueprint(make_client_blueprint(services, jobs))
    a.register_blueprint(make_device_blueprint(services, jobs))
    return a


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def token(services, account, device):
    return services.tokens.issue_token(account.id, {"send", "read"}, None, "t")


def auth(raw):
    return {"Authorization": f"Bearer {raw}"}


@pytest.fixture
def dsign(dev, clock):
    key = dev[1]

    def _sign(path, body=b"", ts=None, bearer="smsgwd_x", method="POST"):
        ts = str(int(clock.t if ts is None else ts))
        msg = f"{method}|{path}|{hashlib.sha256(body).hexdigest()}|{ts}".encode()
        return {"Authorization": f"Bearer {bearer}", "X-Device-Timestamp": ts,
                "X-Device-Signature": key.sign(msg), "Content-Type": "application/json"}
    return _sign
