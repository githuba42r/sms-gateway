import base64
import json
from pathlib import Path

import pytest

from smsgw.config import Settings
from smsgw.crypto.doorbell import open_doorbell
from smsgw.crypto.envelope import EnvelopeCrypto
from smsgw.db.repos import Device, Job
from smsgw.doorbell import DoorbellService
from smsgw.events import NullEventSink
from smsgw.fcm import FcmClient, FcmProvider, FcmResult, validate_service_account

SA = {"type": "service_account", "project_id": "proj-1", "private_key": "x",
      "client_email": "a@b.iam"}
MASTER = b"m" * 32
PUSH_KEY = b"p" * 32


class FakeTransport:
    def __init__(self, status=200, body=None, exc=None):
        self.status, self.body, self.exc, self.calls = status, body or {}, exc, []

    def __call__(self, url, headers, json_body):
        self.calls.append((url, headers, json_body))
        if self.exc:
            raise self.exc
        return self.status, self.body


def client(transport):
    return FcmClient(SA, transport, token_source=lambda: "tok-123")


def test_send_builds_v1_request_high_priority():
    t = FakeTransport()
    r = client(t).send("devtoken", {"p": "c", "i": "iv"})
    assert r.status == "ok"
    url, headers, body = t.calls[0]
    assert url == "https://fcm.googleapis.com/v1/projects/proj-1/messages:send"
    assert headers["Authorization"] == "Bearer tok-123"
    assert body == {"message": {"token": "devtoken", "data": {"p": "c", "i": "iv"},
                                "android": {"priority": "HIGH"}}}


def test_send_rejects_non_string_data():
    with pytest.raises(ValueError):
        client(FakeTransport()).send("t", {"p": 1})


@pytest.mark.parametrize("status,body,expected", [
    (200, {}, "ok"),
    (404, {"error": {"status": "NOT_FOUND"}}, "unregistered"),
    (400, {"error": {"status": "UNREGISTERED"}}, "unregistered"),
    (400, {"error": {"status": "INVALID_ARGUMENT"}}, "invalid"),
    (403, {"error": {"status": "PERMISSION_DENIED"}}, "invalid"),
    (429, {}, "retry"),
    (500, {}, "retry"),
    (503, {}, "retry"),
])
def test_status_mapping(status, body, expected):
    assert client(FakeTransport(status, body)).send("t", {"p": "1"}).status == expected


def test_network_error_is_retry():
    assert client(FakeTransport(exc=OSError("down"))).send("t", {}).status == "retry"


def test_token_source_failure_is_retry():
    def boom():
        raise RuntimeError("no token")
    c = FcmClient(SA, FakeTransport(), token_source=boom)
    assert c.send("t", {}).status == "retry"


def test_validate_service_account_rejects_garbage(tmp_path):
    for bad in ("{not json", {}, {**SA, "private_key": ""}, {"type": "authorized_user"}):
        with pytest.raises(ValueError):
            validate_service_account(bad, token_source_factory=lambda info: (lambda: "t"))
    with pytest.raises(ValueError, match="read"):
        validate_service_account(tmp_path / "missing.json")
    p = tmp_path / "sa.json"
    p.write_text("garbage")
    with pytest.raises(ValueError):
        validate_service_account(p)


def test_validate_service_account_ok_and_token_failure(tmp_path):
    validate_service_account(SA, token_source_factory=lambda info: (lambda: "t"))
    p = tmp_path / "sa.json"
    p.write_text(json.dumps(SA))
    validate_service_account(p, token_source_factory=lambda info: (lambda: "t"))

    def failing(info):
        def src():
            raise RuntimeError("bad key")
        return src
    with pytest.raises(ValueError, match="token"):
        validate_service_account(SA, token_source_factory=failing)


# ---- provider ----
def settings(path=None):
    return Settings(public_url="https://sms.example.com", master_key_file=Path("m"),
                    server_key_file=Path("s"), fcm_service_account=path)


def test_provider_none_when_unconfigured(repos):
    p = FcmProvider(repos.settings, EnvelopeCrypto(MASTER), settings(), transport=FakeTransport())
    assert p.get() is None


def test_provider_setting_then_file_and_refresh(repos, tmp_path):
    crypto = EnvelopeCrypto(MASTER)
    f = tmp_path / "sa.json"
    f.write_text(json.dumps({**SA, "project_id": "from-file"}))
    p = FcmProvider(repos.settings, crypto, settings(f), transport=FakeTransport(),
                    token_source_factory=lambda info: (lambda: "t"))
    c1 = p.get()
    assert c1.project_id == "from-file" and p.get() is c1
    blob = crypto.encrypt(json.dumps({**SA, "project_id": "from-db"}).encode(),
                          b"fcm_service_account")
    repos.settings.set("fcm_service_account", base64.b64encode(blob).decode())
    c2 = p.get()
    assert c2.project_id == "from-db" and p.get() is c2
    p.invalidate()
    assert p.get() is not c2


def test_provider_bad_setting_returns_none(repos):
    repos.settings.set("fcm_service_account", "!!!notb64")
    p = FcmProvider(repos.settings, EnvelopeCrypto(MASTER), settings(), transport=FakeTransport())
    assert p.get() is None


# ---- doorbell ----
class Sink:
    def __init__(self):
        self.events = []

    def on_event(self, event, payload):
        self.events.append((event, payload))


@pytest.fixture
def world(repos):
    crypto = EnvelopeCrypto(MASTER)
    acct = repos.accounts.create("alice")
    dev = repos.devices.create(Device(id="dev1", account_id=acct.id, name="p", fcm_token="FT",
                                      push_key_enc=crypto.encrypt(PUSH_KEY, b"dev1")))
    return crypto, acct, dev


def mk_job(repos, acct, i="j1"):
    return repos.jobs.create(Job(id=i, account_id=acct.id, device_id="dev1", to_enc=b"x",
                                 to_blind="b", text_enc=b"y", created_ts=1, updated_ts=1))


def svc(repos, crypto, fcm, sink=None):
    class P:
        def get(self):
            return fcm
    return DoorbellService(repos, crypto, P(), settings(), sink or NullEventSink(), now=lambda: 100)


def test_ring_payload_decrypts_to_expected_fields(repos, world):
    crypto, acct, dev = world
    t = FakeTransport()
    r = svc(repos, crypto, client(t)).ring(dev, "send", "push-1")
    assert r.status == "ok"
    _, _, body = t.calls[0]
    assert body["message"]["token"] == "FT"
    p = open_doorbell(PUSH_KEY, body["message"]["data"])
    assert p["v"] == 1 and p["type"] == "send" and p["push_id"] == "push-1"
    assert p["server_url"] == "https://sms.example.com"
    assert len(base64.b64decode(p["challenge_key"])) == 16


def test_unregistered_marks_device_and_fails_queued_jobs(repos, world):
    crypto, acct, dev = world
    mk_job(repos, acct)
    sink = Sink()
    t = FakeTransport(404, {"error": {"status": "NOT_FOUND"}})
    r = svc(repos, crypto, client(t), sink).ring(dev, "send", "p2")
    assert r.status == "unregistered"
    assert repos.devices.get("dev1").status == "unregistered"
    j = repos.jobs.get("j1")
    assert j.state == "failed" and j.failure_reason == "device_unregistered"
    assert sink.events and sink.events[0][0] == "device.unregistered"
    assert sink.events[0][1]["device_id"] == "dev1"


def test_not_configured_leaves_jobs_queued(repos, world):
    crypto, acct, dev = world
    mk_job(repos, acct)
    r = svc(repos, crypto, None).ring(dev, "send", "p3")
    assert r.status == "not_configured"
    assert repos.jobs.get("j1").state == "queued"
    assert repos.devices.get("dev1").status == "active"


def test_retry_leaves_state(repos, world):
    crypto, acct, dev = world
    mk_job(repos, acct)
    r = svc(repos, crypto, client(FakeTransport(503))).ring(dev, "ping", "p4")
    assert r.status == "retry"
    assert repos.jobs.get("j1").state == "queued"


def test_ring_without_fcm_token_is_invalid(repos, world):
    crypto, acct, dev = world
    repos.devices.update_fcm_token("dev1", None)
    r = svc(repos, crypto, client(FakeTransport())).ring(repos.devices.get("dev1"), "send", "p5")
    assert r.status == "invalid"
