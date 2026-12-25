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


REAL_UNREG = {"error": {"code": 404, "status": "NOT_FOUND", "details": [
    {"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
     "errorCode": "UNREGISTERED"}]}}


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
    (404, REAL_UNREG, "unregistered"),
    (400, {"error": {"status": "UNREGISTERED"}}, "unregistered"),
    (404, {"error": {"status": "NOT_FOUND"}}, "invalid"),
    (403, {"error": {"status": "PERMISSION_DENIED"}}, "retry"),
    (403, {"error": {"status": "PERMISSION_DENIED", "details": [{"errorCode": "SENDER_ID_MISMATCH"}]}}, "invalid"),
    (401, {}, "retry"),
    (400, {"error": {"status": "INVALID_ARGUMENT"}}, "invalid"),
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
    acct = repos.accounts.create("alice", status="active")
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
    t = FakeTransport(404, REAL_UNREG)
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


def test_plain_404_is_invalid_and_leaves_device_and_jobs(repos, world):
    crypto, acct, dev = world
    mk_job(repos, acct)
    r = svc(repos, crypto, client(FakeTransport(404, {"error": {"status": "NOT_FOUND"}}))
            ).ring(dev, "send", "p6")
    assert (r.status, r.detail) == ("invalid", "not_found")
    assert repos.devices.get("dev1").status == "active"
    assert repos.jobs.get("j1").state == "queued"


def test_403_other_leaves_device(repos, world):
    crypto, acct, dev = world
    r = svc(repos, crypto, client(FakeTransport(403, {"error": {"status": "PERMISSION_DENIED"}}))
            ).ring(dev, "send", "p7")
    assert (r.status, r.detail) == ("retry", "permission_denied")
    assert repos.devices.get("dev1").status == "active"


def test_401_retry_auth_invalidates_token():
    class Src:
        n = 0
        def __call__(self):
            return "tok"
        def invalidate(self):
            self.n += 1
    src = Src()
    r = FcmClient(SA, FakeTransport(401), token_source=src).send("t", {})
    assert (r.status, r.detail) == ("retry", "auth") and src.n == 1


def test_push_key_unreadable(repos, world):
    crypto, acct, dev = world
    import dataclasses
    bad = dataclasses.replace(dev, push_key_enc=EnvelopeCrypto(b"z" * 32).encrypt(PUSH_KEY, b"dev1"))
    r = svc(repos, crypto, client(FakeTransport())).ring(bad, "send", "p8")
    assert (r.status, r.detail) == ("invalid", "push_key_unreadable")


def test_event_sink_failure_is_swallowed(repos, world):
    crypto, acct, dev = world
    class Boom:
        def on_event(self, e, p):
            raise RuntimeError("x")
    r = svc(repos, crypto, client(FakeTransport(404, REAL_UNREG)), Boom()).ring(dev, "send", "p9")
    assert r.status == "unregistered"


def test_sent_data_keys_exact_and_no_secrets_logged(repos, world, caplog):
    import logging
    crypto, acct, dev = world
    t = FakeTransport(404, REAL_UNREG)
    with caplog.at_level(logging.DEBUG):
        svc(repos, crypto, client(t)).ring(dev, "send", "p10")
    body = t.calls[0][2]["message"]
    assert set(body["data"]) == {"p", "i"}
    text = caplog.text
    for secret in ("tok-123", PUSH_KEY.decode(), base64.b64encode(PUSH_KEY).decode(),
                   body["data"]["p"], dev.fcm_token):
        assert secret not in text


# ---- Task 57: a delivered doorbell leaves a content-free trace (a web Resync used to leave none) ----
@pytest.mark.parametrize("status,body,expected", [(200, {}, "ok"), (500, {}, "retry")])
def test_every_ring_is_logged_with_device_type_and_result_only(repos, world, caplog, status, body, expected):
    import logging
    crypto, acct, dev = world
    t = FakeTransport(status, body)
    with caplog.at_level(logging.INFO, logger="smsgw.doorbell"):
        svc(repos, crypto, client(t)).ring(dev, "sync", "sync-abc")
    lines = [r.getMessage() for r in caplog.records if r.name == "smsgw.doorbell"]
    assert lines == [f"doorbell: device=dev1 type=sync result={expected}"]
    data = t.calls[0][2]["message"]["data"]
    for secret in ("tok-123", "FT", "sync-abc", data["p"], data["i"]):
        assert secret not in caplog.text


# ---- Task 38: UNREGISTERED is a compare-and-swap on the token the doorbell was sent to ----
def _repair_during_send(repos, new_token):
    """FCM client whose UNREGISTERED answer arrives after the phone has already repaired its token."""
    class C:
        def send(self, tok, data):
            assert repos.devices.update_fcm_token_if_usable("dev1", new_token) is False   # still `active`
            from smsgw.fcm import FcmResult
            return FcmResult("unregistered")
    return C()


def test_stale_unregistered_answer_does_not_undo_a_landed_repair(repos, world):
    crypto, acct, dev = world
    mk_job(repos, acct)
    sink = Sink()
    r = svc(repos, crypto, _repair_during_send(repos, "NEWTOKEN" * 4), sink).ring(dev, "send", "p20")
    assert r.status == "retry"                                   # scheduler retries with the new token
    d = repos.devices.get("dev1")
    assert d.status == "active" and d.fcm_token == "NEWTOKEN" * 4
    assert repos.jobs.get("j1").state == "queued"               # not failed
    assert sink.events == []


def test_unregistered_for_the_current_token_still_fails_jobs(repos, world):
    crypto, acct, dev = world
    mk_job(repos, acct)
    sink = Sink()
    r = svc(repos, crypto, client(FakeTransport(404, REAL_UNREG)), sink).ring(dev, "send", "p21")
    assert r.status == "unregistered"
    assert repos.devices.get("dev1").status == "unregistered"
    assert repos.jobs.get("j1").failure_reason == "device_unregistered"
    assert sink.events[0][0] == "device.unregistered"


@pytest.mark.parametrize("st", ["blocked", "revoked"])
def test_unregistered_never_overwrites_a_terminal_state(repos, world, st):
    crypto, acct, dev = world
    class C:
        def send(self, tok, data):
            repos.devices.update_status("dev1", st)               # owner blocked it while FCM was answering
            from smsgw.fcm import FcmResult
            return FcmResult("unregistered")
    svc(repos, crypto, C()).ring(dev, "send", "p22")
    assert repos.devices.get("dev1").status == st
