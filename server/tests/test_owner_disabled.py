"""A disabled/rejected/pending owner locks out their devices, webhooks and jobs immediately; data is kept."""
import json

import pytest

from smsgw.jobs import JobError

from e2e_helpers import DeviceClient, make_app, user_session
from jobs.conftest import Clock


def _setup(tmp_path):
    clock = Clock()
    app, fcm, hook = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)
    qr = json.loads(c.post("/api/v1/devices/pair", headers=csrf).json["payload_json"])
    dev = DeviceClient(c, clock)
    assert dev.register(qr["token"]).status_code == 201
    c.put("/api/v1/account/default-device", json={"device_id": dev.device_id}, headers=csrf)
    ns = app.extensions["smsgw"]
    acct = ns.repos.accounts.by_username("alice")
    return app, c, csrf, dev, clock, fcm, hook, ns, acct


@pytest.mark.parametrize("status", ["disabled", "rejected", "pending", "invited", "unverified"])
def test_non_active_owner_devices_get_generic_401_and_reenable_restores(tmp_path, status):
    app, c, csrf, dev, clock, fcm, hook, ns, acct = _setup(tmp_path)
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 200
    ns.repos.accounts.set_status(acct.id, status)
    bodies = []
    for r in (dev.post("/api/v1/device/heartbeat", {"battery": 50}), dev.post("/api/v1/device/jobs/pull"),
              dev.post("/api/v1/device/jobs/x/report", {"state": "sent"}),
              dev.post("/api/v1/device/messages", {"messages": []}), dev.get("/api/v1/device/sync-cursor")):
        assert r.status_code == 401
        bodies.append(r.json)
    assert bodies == [{"error": "device authentication failed"}] * 5
    ns.repos.accounts.set_status(acct.id, "active")
    assert dev.post("/api/v1/device/heartbeat", {"battery": 50}).status_code == 200


def test_webhooks_of_disabled_owner_are_not_enqueued_and_pending_are_failed(tmp_path):
    app, c, csrf, dev, clock, fcm, hook, ns, acct = _setup(tmp_path)
    r = c.post("/api/v1/webhooks", headers=csrf, json={
        "url": "https://hooks.example.com/x", "events": ["message.received", "device.offline"]})
    wid = r.json["id"]
    c.post(f"/api/v1/webhooks/{wid}/test", headers=csrf)           # one pending delivery
    ns.repos.accounts.set_status(acct.id, "disabled")
    ns.webhooks.on_event("device.offline", {"device_id": dev.device_id, "account_id": acct.id})
    assert len(ns.repos.webhooks.list_deliveries(wid, 50)) == 1    # nothing new enqueued
    app.extensions["scheduler"].tick(clock.t)
    assert hook.calls == []
    (d,) = ns.repos.webhooks.list_deliveries(wid, 50)
    assert d.status == "failed" and d.response_prefix == "owner_disabled"
    ns.repos.accounts.set_status(acct.id, "active")                # re-enabling does not resurrect it
    app.extensions["scheduler"].tick(clock.t + 100)
    assert hook.calls == []
    assert ns.repos.webhooks.list_deliveries(wid, 50)[0].status == "failed"


def test_scheduler_never_rings_or_retries_for_disabled_owner_and_fails_queued_jobs(tmp_path):
    app, c, csrf, dev, clock, fcm, hook, ns, acct = _setup(tmp_path)
    fcm.status = 503                                               # doorbell fails -> retry scheduled
    job_id = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "x"}).json["jobs"][0]["id"]
    rings = len(fcm.calls)
    ns.repos.accounts.set_status(acct.id, "disabled")
    clock.t += 31 * 60                                             # retry now due
    app.extensions["scheduler"].tick(clock.t)
    assert len(fcm.calls) == rings
    j = ns.repos.jobs.get(job_id)
    assert j.state == "failed" and j.failure_reason == "owner_disabled"


def test_job_service_guards_direct_paths(tmp_path):
    app, c, csrf, dev, clock, fcm, hook, ns, acct = _setup(tmp_path)
    fcm.status = 503
    job_id = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "x"}).json["jobs"][0]["id"]
    rings = len(fcm.calls)
    ns.repos.accounts.set_status(acct.id, "disabled")
    disabled = ns.repos.accounts.get(acct.id)
    with pytest.raises(JobError):
        ns.jobs.enqueue(disabled, "+61412345678", "nope")
    ns.jobs.retry_doorbell(job_id, int(clock.t) + 3600)
    d = ns.repos.devices.get(dev.device_id)
    assert ns.devices.probe(d).status != "ok"
    assert ns.messages.resync(d).status != "ok"
    assert len(fcm.calls) == rings
