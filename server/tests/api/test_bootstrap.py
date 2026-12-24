"""Task 36: public GET /api/v1/device/bootstrap, and pairing by host + code."""
import json

from smsgw.api.admin import make_admin_blueprint
from smsgw.api.v1_device import make_device_blueprint
from flask import Flask

from .test_pairing import issue, server_key, services, user  # noqa: F401

import pytest

URL = "/api/v1/device/bootstrap"


@pytest.fixture
def app(services):  # noqa: F811
    a = Flask(__name__)
    a.register_blueprint(make_admin_blueprint(services))
    a.register_blueprint(make_device_blueprint(services))
    return a


OPTS = {"projectId": "pid", "applicationId": "app", "apiKey": "key", "gcmSenderId": "123"}


def test_public_shape_and_headers(client, server_key):
    r = client.get(URL)
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "no-store"
    assert r.json == {"v": 1, "server_url": "https://sms.example.com", "pk": server_key.public_pem()}


def test_includes_fcm_when_configured(client, services):
    services.repos.settings.set("fcm_client_options", json.dumps({**OPTS, "extra": "x"}))
    assert client.get(URL).json["fcm"] == OPTS


def test_equals_qr_payload_minus_token_and_expires(client, services, user):
    services.repos.settings.set("fcm_client_options", json.dumps(OPTS))
    qr = json.loads(issue(client, user)["payload_json"])
    anon = client.application.test_client()
    boot = anon.get(URL).json
    qr.pop("token"), qr.pop("expires")
    assert boot == qr


def test_no_secrets(client, user):
    p = issue(client, user)
    body = client.application.test_client().get(URL).get_data(as_text=True)
    for secret in (p["token"], p["code"]):
        assert secret not in body
    j = json.loads(body)
    assert not {"token", "code", "expires", "account", "account_id"} & set(j)


def test_503_without_server_key(settings, make_services):
    svc = make_services(settings)          # no server key -> no pairing service
    app = Flask(__name__)
    app.register_blueprint(make_admin_blueprint(svc))
    app.register_blueprint(make_device_blueprint(svc))
    r = app.test_client().get(URL)
    assert r.status_code == 503 and r.json == {"error": "not_ready"}


def test_rate_limit_per_ip(client):
    for _ in range(60):
        assert client.get(URL).status_code == 200
    r = client.get(URL)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1


def test_pair_by_code_after_bootstrap_then_device_auth(tmp_path):
    """Host + code only: bootstrap -> register by code -> signed heartbeat."""
    from e2e_helpers import DeviceClient, make_app, user_session
    from jobs.conftest import Clock
    clock = Clock()
    app, *_ = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)
    code = c.post("/api/v1/devices/pair", headers=csrf).json["code"]
    anon = app.test_client()
    boot = anon.get(URL).json
    assert boot["server_url"] == "https://sms.example.com" and boot["pk"].startswith("-----BEGIN PUBLIC KEY")
    dev = DeviceClient(anon, clock)
    fcm = "f" * 30
    body = {"code": code.lower(), "fcm_token": fcm, "name": "Pixel", "device_pubkey": dev.key.pem(),
            "signature": dev.key.sign(f"{fcm}|{code.lower()}".encode()), "sims": []}
    r = anon.post("/api/v1/device/register", json=body)
    assert r.status_code == 201, r.json
    dev.auth, dev.device_id = r.json["device_auth"], r.json["device_id"]
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 200
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 200
