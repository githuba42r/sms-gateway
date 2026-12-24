"""Task 39: every device status transition is a compare-and-swap, and the queued-job side effect commits with it.

- a heartbeat only restores `unreachable` -> `active` (WHERE status='unreachable'); a block/unpair/UNREGISTERED that
  lands between authentication and the write is never overwritten (security: a heartbeat must never un-block a phone)
- block / unblock / unpair / doorbell UNREGISTERED change the status only from the expected previous status and fail
  the device's queued jobs IN THE SAME transaction
- a job is only ever created for a device that is `active` at insert time (no queued job for a blocked/unregistered/
  revoked device, whatever the interleaving)
- PUT /device/fcm-token answers the status the write itself saw (never a status a later transaction set)
"""
import json
import threading

import pytest

from smsgw.db.repos import Job
from smsgw.fcm import FcmResult
from smsgw.jobs import DeviceNotConnected

HB = "/api/v1/device/heartbeat"
FCM = "/api/v1/device/fcm-token"


def _job(repos, account, device, jid, created=1):
    return repos.jobs.create(Job(id=jid, account_id=account.id, device_id=device.id, to_enc=b"x", to_blind="b",
                                 text_enc=b"y", state="queued", created_ts=created, updated_ts=created))


def _heartbeat(client, dsign, body=None):
    raw = json.dumps(body or {"battery": 50}).encode()
    return client.post(HB, data=raw, headers=dsign(HB, raw))


# ---- 1. heartbeat never un-blocks ----

@pytest.mark.parametrize("landing", ["blocked", "revoked", "unregistered"])
def test_heartbeat_does_not_overwrite_a_status_set_after_authentication(client, dsign, repos, device, monkeypatch,
                                                                        landing):
    """The device was `unreachable` when DeviceAuth read it; an admin block (or unpair, or a doorbell UNREGISTERED)
    commits before the heartbeat writes. The restore must not turn it back into `active`."""
    repos.devices.update_status(device.id, "unreachable")
    real = repos.devices.update_heartbeat

    def racing(*a, **kw):
        repos.devices.update_status(device.id, landing)        # lands between auth and the heartbeat's own write
        return real(*a, **kw)
    monkeypatch.setattr(repos.devices, "update_heartbeat", racing)
    assert _heartbeat(client, dsign).status_code == 200
    assert repos.devices.get(device.id).status == landing


def test_heartbeat_still_restores_unreachable(client, dsign, repos, device):
    repos.devices.update_status(device.id, "unreachable")
    assert _heartbeat(client, dsign).status_code == 200
    assert repos.devices.get(device.id).status == "active"


def test_blocked_device_heartbeat_is_refused_at_the_gate(client, dsign, repos, device):
    repos.devices.update_status(device.id, "blocked")
    r = _heartbeat(client, dsign)
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}
    assert repos.devices.get(device.id).status == "blocked"


def test_threaded_block_vs_heartbeat_block_always_wins(repos, device, devsvc):
    """Concurrency: the heartbeat runs with the row it authenticated (`unreachable`), the block with its own read.
    Whatever the interleaving, the device ends blocked."""
    for i in range(25):
        repos.devices.update_status(device.id, "unreachable")
        authed = repos.devices.get(device.id)
        go = threading.Barrier(2)
        errors = []

        def hb():
            go.wait()
            try:
                devsvc.heartbeat(authed, {"battery": i})
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        def block():
            go.wait()
            devsvc.block(repos.devices.get(device.id))

        ts = [threading.Thread(target=hb), threading.Thread(target=block)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert not errors
        assert repos.devices.get(device.id).status == "blocked", f"round {i}"


# ---- 2. block / unblock are conditional ----

def test_block_with_a_stale_row_never_overwrites_revoked(repos, device, devsvc):
    stale = repos.devices.get(device.id)                 # read as `active`
    repos.devices.update_status(device.id, "revoked")    # an unpair commits meanwhile
    assert devsvc.block(stale) is False
    assert repos.devices.get(device.id).status == "revoked"


def test_unblock_with_a_stale_row_never_resurrects_a_revoked_device(repos, device, devsvc):
    repos.devices.update_status(device.id, "blocked")
    stale = repos.devices.get(device.id)                 # read as `blocked`
    repos.devices.update_status(device.id, "revoked")    # the owner removed it meanwhile
    assert devsvc.unblock(stale) is False
    assert repos.devices.get(device.id).status == "revoked"


def test_double_block_only_one_wins(repos, device, devsvc):
    a, b = repos.devices.get(device.id), repos.devices.get(device.id)
    assert devsvc.block(a) is True
    assert devsvc.block(b) is False                      # stale `active` row: the CAS sees `blocked`


def test_unblock_restores_active(repos, device, devsvc):
    repos.devices.update_status(device.id, "blocked")
    assert devsvc.unblock(repos.devices.get(device.id)) is True
    assert repos.devices.get(device.id).status == "active"


def test_block_fails_queued_jobs(repos, account, device, devsvc):
    _job(repos, account, device, "j1")
    assert devsvc.block(repos.devices.get(device.id)) is True
    j = repos.jobs.get("j1")
    assert j.state == "failed" and j.failure_reason == "device_blocked"


# ---- jobs are only created for an active device ----

@pytest.mark.parametrize("st", ["blocked", "unregistered", "revoked", "unreachable"])
def test_enqueue_never_queues_for_a_device_that_left_active(jobs, repos, account, device, monkeypatch, st):
    """The device was resolved as `active`; it changes before the job row is written: no job is left queued."""
    real = jobs._resolve_device

    def racing(*a, **kw):
        d = real(*a, **kw)
        repos.devices.update_status(device.id, st)
        return d
    monkeypatch.setattr(jobs, "_resolve_device", racing)
    with pytest.raises(DeviceNotConnected):
        jobs.enqueue(account, "+61412345678", "hi")
    assert repos.jobs.list_queued_for_device(device.id) == []


def test_repo_create_if_device_active(repos, account, device):
    j = Job(id="c1", account_id=account.id, device_id=device.id, to_enc=b"x", to_blind="b", text_enc=b"y",
            created_ts=1, updated_ts=1)
    assert repos.jobs.create_if_device_active(j) is True
    assert repos.jobs.get("c1").state == "queued"
    repos.devices.update_status(device.id, "blocked")
    j2 = Job(id="c2", account_id=account.id, device_id=device.id, to_enc=b"x", to_blind="b", text_enc=b"y",
             created_ts=1, updated_ts=1)
    assert repos.jobs.create_if_device_active(j2) is False
    assert repos.jobs.get("c2") is None


# ---- 4. fcm-token answers the status its own write saw ----

def test_fcm_token_reply_status_is_the_in_transaction_status(client, dsign, repos, device, monkeypatch):
    real = repos.devices.repair_fcm_token if hasattr(repos.devices, "repair_fcm_token") else None
    name = "repair_fcm_token" if real else "update_fcm_token_if_usable"
    real = getattr(repos.devices, name)

    def then_blocked(*a, **kw):
        out = real(*a, **kw)
        repos.devices.update_status(device.id, "blocked")    # an admin block commits right after the repair write
        return out
    monkeypatch.setattr(repos.devices, name, then_blocked)
    raw = json.dumps({"fcm_token": "n" * 40}).encode()
    r = client.put(FCM, data=raw, headers=dsign(FCM, raw, method="PUT"))
    assert r.status_code == 200
    assert r.json["status"] in ("online", "stale", "unreachable")


# ---- 5. doorbell UNREGISTERED: CAS and job failure in one transaction ----

class _Client:
    def __init__(self, answer):
        self.answer, self.sent = answer, []

    def send(self, token, data):
        self.sent.append(token)
        return self.answer() if callable(self.answer) else self.answer


class _Prov:
    def __init__(self, client):
        self.c = client

    def get(self):
        return self.c


@pytest.fixture
def realbell(repos, services, settings, events, clock):
    from smsgw.doorbell import DoorbellService

    def make(answer):
        return DoorbellService(repos, services.crypto, _Prov(_Client(answer)), settings, events, clock)
    return make


def _pushable(repos, services, device, token="sent-token-aaaaaaaaaaaa"):
    from sqlalchemy import update
    from smsgw.db import schema as s
    with repos.devices.engine.begin() as c:
        c.execute(update(s.devices).where(s.devices.c.id == device.id).values(
            fcm_token=token, push_key_enc=services.crypto.encrypt(b"k" * 32, device.id.encode())))
    return repos.devices.get(device.id)


def test_unregistered_fails_queued_jobs_with_the_status_change(repos, services, account, device, realbell, events):
    d = _pushable(repos, services, device)
    _job(repos, account, device, "q1")
    _job(repos, account, device, "q2")
    res = realbell(FcmResult("unregistered")).ring(d, "send", "q1")
    assert res.status == "unregistered"
    assert repos.devices.get(device.id).status == "unregistered"
    assert {repos.jobs.get(x).state for x in ("q1", "q2")} == {"failed"}
    (ev,) = [p for e, p in events.events if e == "device.unregistered"]
    assert ev["failed_jobs"] == 2


def test_unregistered_job_failure_does_not_touch_jobs_queued_after_a_repair(repos, services, account, device,
                                                                            realbell, monkeypatch):
    """The window the ledger names: the CAS commits, a repair (new token, back to `active`) and a NEW job land, and
    only then the old code listed the queued jobs and failed the new one too. Now both writes are one transaction."""
    d = _pushable(repos, services, device)
    _job(repos, account, device, "old")
    real_list = repos.jobs.list_queued_for_device
    fired = []

    def window(device_id):
        if not fired:
            fired.append(1)
            assert repos.devices.update_fcm_token_if_usable(device.id, "fresh-token-bbbbbbbbbbbbbbb") is True
            _job(repos, account, device, "new", created=99)
        return real_list(device_id)
    monkeypatch.setattr(repos.jobs, "list_queued_for_device", window)
    realbell(FcmResult("unregistered")).ring(d, "send", "old")
    assert repos.jobs.get("old").state == "failed"
    assert repos.jobs.get("new") is None or repos.jobs.get("new").state == "queued"


def test_unregistered_cas_lost_leaves_jobs_alone(repos, services, account, device, realbell):
    d = _pushable(repos, services, device)
    _job(repos, account, device, "q1")
    repos.devices.update_fcm_token(device.id, "another-token-cccccccccccc")   # a repair landed while FCM answered
    res = realbell(FcmResult("unregistered")).ring(d, "send", "q1")
    assert res.status == "retry"
    assert repos.jobs.get("q1").state == "queued" and repos.devices.get(device.id).status == "active"


def test_threaded_unregistered_vs_enqueue_never_leaves_a_queued_job(repos, services, account, device, realbell,
                                                                    jobs):
    """Invariant under real interleavings: whenever the device ends `unregistered`, it has no queued job."""
    for i in range(15):
        repos.devices.update_status(device.id, "active")
        d = _pushable(repos, services, device, token=f"tok-{i:03d}-" + "a" * 20)
        bell = realbell(FcmResult("unregistered"))
        go = threading.Barrier(2)

        def ring():
            go.wait()
            bell.ring(d, "ping", f"p{i}")

        def send():
            go.wait()
            try:
                jobs.enqueue(account, "+61412345678", f"m{i}")
            except DeviceNotConnected:
                pass

        ts = [threading.Thread(target=ring), threading.Thread(target=send)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        if repos.devices.get(device.id).status == "unregistered":
            assert repos.jobs.list_queued_for_device(device.id) == [], f"round {i}"
