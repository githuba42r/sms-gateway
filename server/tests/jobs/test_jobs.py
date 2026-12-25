import base64
import json
import logging

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from smsgw.db.repos import Device
from smsgw.fcm import FcmResult
from smsgw.jobs import (DOORBELL_MAX_ATTEMPTS, DOORBELL_RETRY_S, BadRequest, Forbidden,
                        InvalidTransition, NoDevice, NoConnectedDevice, DeviceNotConnected, PushUnavailable)
from smsgw.phone import mask_number, normalise_number

from .conftest import auth


# ---- phone ----
def test_normalise_number_cases():
    assert normalise_number("0412 345 678", "AU") == "+61412345678"
    assert normalise_number("+61 412345678", "AU") == "+61412345678"
    for bad in ("abc", "", "   ", "12"):
        with pytest.raises(ValueError):
            normalise_number(bad, "AU")


def test_mask_number_last_three_only():
    assert mask_number("+61412345678") == "+********678"


# ---- enqueue ----
def test_enqueue_uses_account_and_device_defaults(repos, jobs, account, device, bell):
    repos.accounts.set_default_device(account.id, device.id)
    account = repos.accounts.get(account.id)
    [j] = jobs.enqueue(account, "0412 345 678", "hi")
    assert j.device_id == device.id and j.state == "queued"
    assert j.sim_subscription_id == 5          # SIM flagged default
    assert bell.rings == [(device.id, "send", j.id)]
    assert jobs.decrypt_to(j) == "+61412345678" and jobs.decrypt_text(j) == "hi"
    repos.devices.set_default_sim(device.id, 3)
    [j2] = jobs.enqueue(account, "0412345678", "hi")
    assert j2.sim_subscription_id == 3         # device.default_sim wins


def test_enqueue_falls_back_to_only_online_device(jobs, account, device):
    [j] = jobs.enqueue(account, "0412345678", "hi")
    assert j.device_id == device.id


def test_no_usable_device_409(repos, jobs, account, device, clock):
    repos.devices.update_status(device.id, "unreachable")     # "connected" = status active (task 49)
    with pytest.raises(NoConnectedDevice):
        jobs.enqueue(account, "0412345678", "hi")
    with pytest.raises(DeviceNotConnected):
        jobs.enqueue(account, "0412345678", "hi", device_id=device.id)
    with pytest.raises(NoDevice):
        jobs.enqueue(account, "0412345678", "hi", device_id="nope")
    other = repos.accounts.create("bob", status="active", now=1)
    repos.devices.create(Device(id="devB", account_id=other.id, name="x"))
    with pytest.raises(NoDevice):
        jobs.enqueue(account, "0412345678", "hi", device_id="devB")


def test_token_device_restriction(repos, jobs, account, device):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="2"))
    with pytest.raises(Forbidden):
        jobs.enqueue(account, "0412345678", "hi", device_id="dev2", restrict_device_id=device.id)
    [j] = jobs.enqueue(account, "0412345678", "hi", restrict_device_id=device.id)
    assert j.device_id == device.id


def test_sim_validation(jobs, account, device):
    [j] = jobs.enqueue(account, "0412345678", "hi", sim=3)
    assert j.sim_subscription_id == 3
    with pytest.raises(BadRequest):
        jobs.enqueue(account, "0412345678", "hi", sim=99)
    with pytest.raises(BadRequest):
        jobs.enqueue(account, "0412345678", "hi", sim="abc")


def test_validation_limits(jobs, account, device):
    for kw in ({"to": "abc"}, {"to": []}, {"to": ["0412345678"] * 21}, {"text": ""},
               {"text": "  \n"}, {"text": "x" * 1601}):
        args = {"to": "0412345678", "text": "hi", **kw}
        with pytest.raises(BadRequest):
            jobs.enqueue(account, args["to"], args["text"])
    assert len(jobs.enqueue(account, ["0412345678"] * 20, "x" * 1600)) == 20


def test_idempotency_key_returns_same_job(jobs, account, device, bell):
    [a] = jobs.enqueue(account, "0412345678", "hi", idempotency_key="k1")
    [b] = jobs.enqueue(account, "0412345678", "hi", idempotency_key="k1")
    assert a.id == b.id and len(bell.rings) == 1
    two = jobs.enqueue(account, ["0412345678", "0412345679"], "hi", idempotency_key="m")
    again = jobs.enqueue(account, ["0412345678", "0412345679"], "hi", idempotency_key="m")
    assert [j.id for j in two] == [j.id for j in again] and len(set(j.id for j in two)) == 2


def test_not_configured_503_and_nothing_stored(repos, jobs, account, device, bell):
    bell.is_configured = False
    with pytest.raises(PushUnavailable):
        jobs.enqueue(account, "0412345678", "hi")
    assert repos.jobs.list_for_account(account.id) == []
    bell.is_configured = True
    bell.result = FcmResult("not_configured")   # race: configured() lied
    with pytest.raises(PushUnavailable):
        jobs.enqueue(account, "0412345678", "hi")
    assert [j.state for j in repos.jobs.list_for_account(account.id)] == ["failed"]


def test_ring_retry_schedules_doorbell_retries(repos, jobs, account, device, bell, clock):
    bell.result = FcmResult("retry")
    [j] = jobs.enqueue(account, "0412345678", "hi")
    assert j.state == "queued" and j.doorbell_attempts == 1
    assert j.next_doorbell_ts == int(clock.t) + DOORBELL_RETRY_S
    assert jobs.due_for_doorbell(int(clock.t)) == []
    due_at = j.next_doorbell_ts
    assert [x.id for x in jobs.due_for_doorbell(due_at)] == [j.id]
    for n in range(2, DOORBELL_MAX_ATTEMPTS + 1):
        j = jobs.retry_doorbell(j.id, due_at)
        assert j.doorbell_attempts == n
        due_at += DOORBELL_RETRY_S
    assert j.next_doorbell_ts is None and j.state == "queued"   # gave up, still queued
    assert jobs.due_for_doorbell(10**9) == []
    bell.result = FcmResult("invalid")
    [k] = jobs.enqueue(account, "0412345679", "hi")
    assert k.next_doorbell_ts is not None
    bell.result = FcmResult("ok")
    k = jobs.retry_doorbell(k.id, int(clock.t))
    assert k.next_doorbell_ts is None and k.doorbell_attempts == 2


def test_logs_mask_numbers(jobs, account, device, caplog):
    with caplog.at_level(logging.DEBUG):
        jobs.enqueue(account, "0412345678", "secret text")
    out = caplog.text
    assert "678" in out and "412345678" not in out and "secret text" not in out


# ---- pull ----
def verify(server_key, body, sig):
    pub = load_pem_public_key(server_key.public_pem().encode())
    pub.verify(base64.b64decode(sig), body, padding.PKCS1v15(), hashes.SHA256())


def test_pull_takes_lease_once(jobs, account, device, clock, server_key, settings):
    [j] = jobs.enqueue(account, "0412345678", "hello")
    m = jobs.pull(device)
    verify(server_key, m.body, m.signature)
    d = json.loads(m.body)
    assert d["job_id"] == j.id and d["to"] == "+61412345678" and d["text"] == "hello"
    assert d["sim_subscription_id"] == 5 and d["lease_expires"] == int(clock.t) + settings.lease_s
    assert d["challenge"]
    assert jobs.pull(device) is None


def test_pull_only_own_device_jobs(repos, jobs, account, device):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="2"))
    jobs.enqueue(account, "0412345678", "hello", device_id="dev1")
    assert jobs.pull(repos.devices.get("dev2")) is None


# ---- report ----
def leased(jobs, account, device, n=1):
    jobs.enqueue(account, "0412345678", "hi")
    return jobs.pull(device).job_id


def test_report_flow_and_events(jobs, account, device, events):
    jid = leased(jobs, account, device)
    assert jobs.report(device, jid, "sent", {"total": 1, "sent": 1}).state == "sent"
    assert jobs.report(device, jid, "delivered", {"total": 1, "sent": 1, "delivered": 1}).state == "delivered"
    assert [e for e, _ in events.events] == ["message.sent", "message.delivered"]
    p = events.events[0][1]
    assert p["job_id"] == jid and p["account_id"] == account.id and p["device_id"] == device.id
    assert "to" not in p and "text" not in p


def test_multipart_rollup_states(repos, jobs, account, device, events):
    jid = leased(jobs, account, device)
    seg = lambda **k: {"total": 3, "sent": 0, "delivered": 0, "failed": 0, **k}
    assert jobs.report(device, jid, "sent", seg(sent=1)).state == "leased"
    assert jobs.report(device, jid, "sent", seg(sent=2)).state == "leased"
    j = jobs.report(device, jid, "sent", seg(sent=3))
    assert j.state == "sent" and j.segments_sent == 3 and j.segments_total == 3
    assert jobs.report(device, jid, "delivered", seg(sent=3, delivered=2)).state == "sent"
    assert jobs.report(device, jid, "delivered", seg(sent=3, delivered=3)).state == "delivered"
    # any failed segment fails the message
    jid2 = leased(jobs, account, device)
    assert jobs.report(device, jid2, "sent", seg(sent=2, failed=1)).state == "failed"
    assert [e for e, _ in events.events] == ["message.sent", "message.delivered", "message.failed"]


def test_invalid_transitions(jobs, account, device):
    jobs.enqueue(account, "0412345678", "hi")
    qid = jobs.due_for_doorbell  # noqa: F841
    queued = jobs._r.jobs.list_queued_for_device(device.id)[0]
    with pytest.raises(InvalidTransition):
        jobs.report(device, queued.id, "sent")         # not leased yet
    jobs.pull(device)
    with pytest.raises(InvalidTransition):
        jobs.report(device, queued.id, "delivered")    # leased -> delivered
    jobs.report(device, queued.id, "failed", reason="radio_off")
    assert jobs._r.jobs.get(queued.id).failure_reason == "radio_off"
    for s in ("sent", "delivered"):
        with pytest.raises(InvalidTransition):
            jobs.report(device, queued.id, s)          # failed is terminal
    with pytest.raises(BadRequest):
        jobs.report(device, queued.id, "queued")


def test_report_repeat_is_idempotent(jobs, account, device, events):
    jid = leased(jobs, account, device)
    jobs.report(device, jid, "sent")
    assert jobs.report(device, jid, "sent").state == "sent"
    assert len(events.events) == 1


def test_report_from_other_device_403(repos, jobs, account, device):
    jid = leased(jobs, account, device)
    other = repos.devices.create(Device(id="dev2", account_id=account.id, name="2"))
    with pytest.raises(Forbidden):
        jobs.report(other, jid, "sent")


# ---- expiry ----
def test_lease_expiry_marks_unknown_and_never_rings_again(repos, jobs, account, device, bell, clock, settings):
    [j] = jobs.enqueue(account, "0412345678", "hi")
    jobs.pull(device)
    n = len(bell.rings)
    jobs.expire_sweep(int(clock.t) + settings.lease_s)           # not yet expired (strict <)
    assert repos.jobs.get(j.id).state == "leased"
    jobs.expire_sweep(int(clock.t) + settings.lease_s + 1)
    u = repos.jobs.get(j.id)
    assert u.state == "unknown" and u.failure_reason == "lease_expired"
    jobs.expire_sweep(int(clock.t) + 10**7)
    assert repos.jobs.get(j.id).state == "unknown"               # never requeued
    assert jobs.pull(device) is None and len(bell.rings) == n
    assert jobs.due_for_doorbell(10**9) == []


def test_stale_queued_expires(repos, jobs, account, device, clock, settings):
    [j] = jobs.enqueue(account, "0412345678", "hi")
    jobs.expire_sweep(int(clock.t) + settings.job_ttl_s - 1)
    assert repos.jobs.get(j.id).state == "queued"
    jobs.expire_sweep(int(clock.t) + settings.job_ttl_s)
    e = repos.jobs.get(j.id)
    assert e.state == "expired" and e.failure_reason == "ttl"


def test_late_report_overrides_unknown_but_expired_is_final(repos, jobs, account, device, clock, settings, events):
    jid = leased(jobs, account, device)
    jobs.expire_sweep(int(clock.t) + settings.lease_s + 1)
    j = jobs.report(device, jid, "delivered", {"total": 1, "sent": 1, "delivered": 1})
    assert j.state == "delivered" and j.failure_reason == "late_report_after_unknown"
    assert events.events[-1][0] == "message.delivered" and events.events[-1][1]["late"] is True
    [k] = jobs.enqueue(account, "0412345678", "hi")
    jobs.expire_sweep(int(clock.t) + settings.job_ttl_s)
    # Task 71 (N3): an expired job was never leased, so the phone never had it: no report can change it
    for st in ("sent", "delivered", "failed"):
        with pytest.raises(InvalidTransition):
            jobs.report(device, k.id, st)
    assert repos.jobs.get(k.id).state == "expired"
    assert jobs.pull(device) is None                              # still never resent


# ---- HTTP ----
def test_http_send_status_and_auth(client, token, repos, account, device, bell):
    assert client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"}).status_code == 401
    r = client.post("/api/v1/messages", json={"to": ["0412345678", "+61 412 345 679"], "text": "hi"},
                    headers=auth(token))
    assert r.status_code == 202
    js = r.get_json()["jobs"]
    assert [j["to_masked"] for j in js] == ["+********678", "+********679"]
    assert all(j["state"] == "queued" for j in js)
    s = client.get(f"/api/v1/messages/{js[0]['id']}", headers=auth(token))
    assert s.status_code == 200
    b = s.get_json()
    assert b["state"] == "queued" and b["to_masked"] == "+********678" and "text" not in b
    assert set(b["segments"]) == {"total", "sent", "delivered", "failed"}


def test_http_errors(client, token, services, account, device, bell, repos, clock):
    h = auth(token)
    post = lambda body, hh=h: client.post("/api/v1/messages", json=body, headers=hh)
    assert post({"to": "abc", "text": "hi"}).status_code == 422
    assert post({"to": "0412345678", "text": " "}).status_code == 422
    assert post({"to": "0412345678", "text": "hi", "sim": 42}).status_code == 422
    read_only = auth(services.tokens.issue_token(account.id, {"read"}, None, "r"))
    assert post({"to": "0412345678", "text": "hi"}, read_only).status_code == 403
    bell.is_configured = False
    r = post({"to": "0412345678", "text": "hi"})
    assert r.status_code == 503 and r.get_json()["error"] == "push_unavailable"
    bell.is_configured = True
    repos.devices.update_status(device.id, "unreachable")
    r = post({"to": "0412345678", "text": "hi"})
    assert r.status_code == 409 and r.get_json()["error"] == "no_connected_device"
    r = post({"to": "0412345678", "text": "hi", "device_id": "nope"})
    assert r.status_code == 409 and r.get_json()["error"] == "no_device"


def test_http_idempotency_returns_200(client, token, device):
    h = {**auth(token), "Idempotency-Key": "abc"}
    r1 = client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"}, headers=h)
    r2 = client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"}, headers=h)
    assert (r1.status_code, r2.status_code) == (202, 200)
    assert r1.get_json() == r2.get_json()


def test_http_status_owner_only_and_scope(client, token, services, repos, account, device):
    jid = client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"},
                      headers=auth(token)).get_json()["jobs"][0]["id"]
    bob = repos.accounts.create("bob", status="active", now=1)
    bt = services.tokens.issue_token(bob.id, {"read"}, None, "b")
    assert client.get(f"/api/v1/messages/{jid}", headers=auth(bt)).status_code == 404
    rt = services.tokens.issue_token(account.id, {"read"}, None, "r")
    assert client.get(f"/api/v1/messages/{jid}", headers=auth(rt)).status_code == 200
    assert client.get("/api/v1/messages/nope", headers=auth(token)).status_code == 404


def test_http_token_device_restriction(client, services, repos, account, device):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="2"))
    t = services.tokens.issue_token(account.id, {"send"}, "dev2", "r")
    r = client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi", "device_id": "dev1"},
                    headers=auth(t))
    assert r.status_code == 403
    assert client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"},
                       headers=auth(t)).status_code == 202   # restricted token targets its own device


def test_http_pull_and_report(client, token, dsign, device, server_key):
    assert client.post("/api/v1/device/jobs/pull", headers=dsign("/api/v1/device/jobs/pull")).status_code == 204
    jid = client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"},
                      headers=auth(token)).get_json()["jobs"][0]["id"]
    r = client.post("/api/v1/device/jobs/pull", headers=dsign("/api/v1/device/jobs/pull"))
    assert r.status_code == 200
    verify(server_key, r.get_data(), r.headers["X-Manifest-Signature"])
    assert r.get_json()["job_id"] == jid
    assert client.post("/api/v1/device/jobs/pull", headers=dsign("/api/v1/device/jobs/pull")).status_code == 204
    path = f"/api/v1/device/jobs/{jid}/report"
    body = json.dumps({"state": "sent", "segments": {"total": 1, "sent": 1}}).encode()
    r = client.post(path, data=body, headers=dsign(path, body))
    assert r.status_code == 200 and r.get_json()["state"] == "sent"
    bad = json.dumps({"state": "queued"}).encode()
    assert client.post(path, data=bad, headers=dsign(path, bad)).status_code == 422
    back = json.dumps({"state": "sent", "segments": {"total": 1, "sent": 1, "failed": 0}}).encode()
    inv = json.dumps({"state": "failed"}).encode()
    assert client.post(path, data=inv, headers=dsign(path, inv)).status_code == 200
    again = json.dumps({"state": "delivered"}).encode()
    assert client.post(path, data=again, headers=dsign(path, again)).status_code == 409
    assert client.post(path, data=again).status_code == 401


def test_http_report_other_device_403_and_unknown_404(client, token, repos, account, device, dsign):
    import hashlib
    jid = client.post("/api/v1/messages", json={"to": "0412345678", "text": "hi"},
                      headers=auth(token)).get_json()["jobs"][0]["id"]
    # move job to a different device
    from sqlalchemy import update
    from smsgw.db import schema
    repos.devices.create(Device(id="dev2", account_id=account.id, name="2"))
    with repos.jobs.engine.begin() as c:
        c.execute(update(schema.jobs).where(schema.jobs.c.id == jid).values(device_id="dev2"))
    path = f"/api/v1/device/jobs/{jid}/report"
    body = b'{"state":"sent"}'
    assert client.post(path, data=body, headers=dsign(path, body)).status_code == 403
    p2 = "/api/v1/device/jobs/nope/report"
    assert client.post(p2, data=body, headers=dsign(p2, body)).status_code == 404


def test_pull_never_leases_job_past_ttl(jobs, repos, account, dev, clock, settings):
    d, _ = dev
    [j] = jobs.enqueue(account, "+61412345678", "old")
    clock.t += settings.job_ttl_s + 1
    assert jobs.pull(d) is None
    assert repos.jobs.get(j.id).state == "expired"
