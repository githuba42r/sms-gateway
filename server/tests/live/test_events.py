"""GET /api/v1/events (Task 48): format, authorisation, publishing hooks, resume, caps, cleanup, data minimisation."""
import re

import pytest

from contacts.conftest import SAMPLE
from e2e_helpers import DeviceClient, admin_session, user_session
from smsgw.live import LiveHub, LiveJobRepo

from .conftest import LiveWorld, Sse

ID_RE = re.compile(r"^[0-9a-f]{8}-\d+$")


def _issue(lw):
    r = lw.client.post("/api/v1/devices/pair", headers=lw.csrf)
    assert r.status_code == 200, r.json
    return r.json


def _pair(lw, name="Galaxy", fcm_token="fcm-77", client=None, csrf=None):
    qr = (client or lw.client).post("/api/v1/devices/pair", headers=csrf or lw.csrf).json
    dev = DeviceClient(lw.app.test_client(), lw.clock)
    assert dev.register(qr["code"], name=name, fcm_token=fcm_token).status_code == 201
    return dev, qr


def _ids(s: Sse):
    return [f["id"] for f in s.frames if f["id"]]


# ---- format ----
def test_stream_headers_and_greeting(lw):
    r = lw.open()
    assert r.status_code == 200
    assert r.mimetype == "text/event-stream"
    assert "no-store" in r.headers["Cache-Control"]
    assert r.headers["X-Accel-Buffering"] == "no"
    s = Sse(r)
    assert s.until(lambda s: s.frames)
    assert s.frames[0]["retry"] == 3000
    s.close()


def test_keepalive_comment(lw):
    s = lw.stream()
    assert s.until(lambda s: any("keepalive" in f["comments"] for f in s.frames), 2.0)
    s.close()


def test_frames_have_monotonic_ids(lw):
    s = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 50})
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 51})
    assert s.until(lambda s: len(s.events("device.updated")) >= 2)
    ids = _ids(s)
    assert all(ID_RE.match(i) for i in ids)
    nums = [int(i.split("-")[1]) for i in ids]
    assert nums == sorted(nums) and len(set(nums)) == len(nums)
    s.close()


# ---- authorisation ----
def test_anonymous_is_401(lw):
    assert lw.app.test_client().get("/api/v1/events").status_code == 401


def test_admin_is_403(lw):
    r = lw.admin.get("/api/v1/events", buffered=False)
    assert r.status_code == 403
    assert r.json["error"] == "admin_cannot_use_user_features"


def test_token_needs_read_scope(lw):
    assert lw.open(headers=lw.token(["send"])).status_code == 403
    r = lw.open(headers=lw.token(["read"]))
    assert r.status_code == 200
    r.close()


def test_other_accounts_never_see_my_events(lw):
    bob_client, bob_csrf, bob_dev = lw.other_user("bob")
    bob = lw.stream(client=bob_client)
    mine = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 42})
    mine.wait_event("device.updated")
    bob.drain(0.5)
    assert not bob.events(), bob.raw
    bob_dev.post("/api/v1/device/heartbeat", {"battery": 43})
    ev = bob.wait_event("device.updated")
    assert ev["data"]["id"] == bob_dev.device_id
    mine.drain(0.3)
    assert all(f["data"]["id"] == lw.dev.device_id for f in mine.events("device.updated"))
    bob.close(); mine.close()


def test_device_restricted_token_only_sees_its_device(lw):
    tablet = lw.more_device("Tablet", "fcm-2")
    s = lw.stream(headers=lw.token(["read"], device_id=lw.dev.device_id))
    tablet.post("/api/v1/device/heartbeat", {"battery": 10})
    _issue(lw)                                        # pairing events have no device: not for a restricted token
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 11})
    ev = s.wait_event("device.updated")
    s.drain(0.3)
    assert {f["data"]["id"] for f in s.events("device.updated")} == {lw.dev.device_id}
    assert ev["data"]["battery"] == 11
    s.close()


def test_disabled_account_ends_the_stream(lw):
    s = lw.stream()
    lw.ns.repos.accounts.set_status(lw.acct.id, "disabled")
    assert s.ended(3.0)
    assert lw.hub.stream_count() == 0


def test_revoked_token_ends_the_stream(lw):
    s = lw.stream(headers=lw.token(["read"]))
    tok = lw.ns.repos.tokens.list_for_account(lw.acct.id)[-1]
    lw.ns.repos.tokens.revoke(tok.id)
    assert s.ended(3.0)


# ---- publishing hooks ----
def test_device_paired_for_the_pending_code(lw):
    s = lw.stream()
    dev, qr = _pair(lw)
    ev = s.wait_event("device.paired")
    assert ev["data"] == {"device_id": dev.device_id, "name": "Galaxy", "repaired": False,
                          "pairing_id": qr["pairing_id"]}
    s.close()


def test_repair_is_flagged(lw):
    qr = _issue(lw)
    hw = "a" * 64
    dev = DeviceClient(lw.app.test_client(), lw.clock)
    body = lambda proof: {"code": proof, "fcm_token": "fcm-hw-00000000000000000", "name": "Same phone", "device_pubkey": dev.key.pem(),
                          "signature": dev.key.sign(f"fcm-hw-00000000000000000|{proof}".encode()), "sims": [], "hardware_id": hw}
    assert dev.c.post("/api/v1/device/register", json=body(qr["code"])).status_code == 201
    s = lw.stream()
    qr2 = _issue(lw)
    assert dev.c.post("/api/v1/device/register", json=body(qr2["code"])).status_code == 201
    ev = s.wait_event("device.paired")
    assert ev["data"]["repaired"] is True and ev["data"]["pairing_id"] == qr2["pairing_id"]
    s.close()


def test_heartbeat_publishes_the_devices_view(lw):
    s = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 77, "network": "wifi"})
    ev = s.wait_event("device.updated")
    listed = lw.client.get("/api/v1/devices").json["devices"]
    assert ev["data"] == next(d for d in listed if d["id"] == lw.dev.device_id)
    s.close()


def test_rename_and_default_publish_updates(lw):
    s = lw.stream()
    lw.client.patch(f"/api/v1/devices/{lw.dev.device_id}", headers=lw.csrf, json={"name": "Renamed"})
    assert s.until(lambda s: any(f["data"]["name"] == "Renamed" for f in s.events("device.updated")))
    lw.client.put("/api/v1/account/default-device", headers=lw.csrf, json={"device_id": lw.dev.device_id})
    assert s.until(lambda s: any(f["data"]["is_default"] for f in s.events("device.updated")))
    s.close()


def test_remove_publishes_device_removed(lw):
    s = lw.stream()
    r = lw.client.delete(f"/api/v1/devices/{lw.dev.device_id}", headers=lw.csrf, json={"confirm": "remove"})
    assert r.status_code == 200
    ev = s.wait_event("device.removed")
    assert ev["data"] == {"device_id": lw.dev.device_id}
    s.close()


def test_contacts_sync_complete_publishes(lw):
    s = lw.stream()
    assert lw.upload(SAMPLE).status_code == 200
    ev = s.wait_event("contacts.synced")
    assert ev["data"] == {"device_id": lw.dev.device_id, "last_complete_ts": int(lw.clock.t), "count": 3}
    s.close()


def test_contacts_partial_page_does_not_publish(lw):
    s = lw.stream()
    assert lw.upload(SAMPLE, final=False).status_code == 200
    s.drain(0.4)
    assert not s.events("contacts.synced")
    s.close()


def test_job_lifecycle_publishes_job_updated(lw):
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 90})
    s = lw.stream()
    r = lw.client.post("/api/v1/messages", headers=lw.csrf, json={"to": "+61412345678", "text": "hello there"})
    assert r.status_code == 202, r.json
    job_id = r.json["jobs"][0]["id"]
    assert s.until(lambda s: any(f["data"]["state"] == "queued" for f in s.events("job.updated")))
    assert lw.dev.post("/api/v1/device/jobs/pull").status_code == 200
    assert s.until(lambda s: any(f["data"]["state"] == "leased" for f in s.events("job.updated")))
    lw.dev.post(f"/api/v1/device/jobs/{job_id}/report", {"state": "sent", "segments": {"total": 1, "sent": 1}})
    assert s.until(lambda s: any(f["data"]["state"] == "sent" for f in s.events("job.updated")))
    for f in s.events("job.updated"):
        assert set(f["data"]) == {"job_id", "device_id", "state"} and f["data"]["job_id"] == job_id
    s.close()


def test_ingest_publishes_message_new_without_content(lw):
    s = lw.stream()
    r = lw.dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": "m1", "direction": "in", "address": "+61412345678", "body": "TOP SECRET BODY",
         "sim_subscription_id": 1, "ts_ms": 1_700_000_000_000}]})
    assert r.status_code == 200, r.json
    ev = s.wait_event("message.new")
    assert set(ev["data"]) == {"device_id", "message_ids", "count"}
    assert ev["data"]["count"] == 1 and len(ev["data"]["message_ids"]) == 1
    assert "TOP SECRET" not in s.raw and "412345678" not in s.raw
    s.close()


def test_pairing_expired_event(lw):
    s = lw.stream()
    qr = _issue(lw)
    lw.clock.t += 15 * 60 + 1
    ev = s.wait_event("pairing.expired")
    assert ev["data"] == {"pairing_id": qr["pairing_id"]}
    s.close()


def test_used_code_never_reports_expired(lw):
    s = lw.stream()
    _pair(lw)
    s.wait_event("device.paired")
    lw.clock.t += 15 * 60 + 1
    s.drain(0.4)
    assert not s.events("pairing.expired")
    s.close()


# ---- resume ----
def test_last_event_id_replays_missed_events(lw):
    keep = lw.stream()            # keeps the account "listening" so events are kept in the ring
    s = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 1})
    first = s.wait_event("device.updated")
    s.close()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 2})
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 3})
    r = lw.open(headers={"Last-Event-ID": first["id"]})
    s2 = Sse(r)
    assert s2.until(lambda s: len(s.events("device.updated")) >= 2)
    assert [f["data"]["battery"] for f in s2.events("device.updated")][:2] == [2, 3]
    assert not s2.events("resync")
    # the query-string form (a fresh EventSource cannot set the header) works the same
    s3 = Sse(lw.open(query_string={"last_event_id": first["id"]}))
    assert s3.until(lambda s: len(s.events("device.updated")) >= 2)
    keep.close(); s2.close(); s3.close()


def test_foreign_epoch_gets_resync(lw):
    s = Sse(lw.open(headers={"Last-Event-ID": "deadbeef-5"}))
    ev = s.wait_event("resync")
    assert ID_RE.match(ev["id"])
    s.close()


def test_gap_while_nobody_listened_gets_resync(lw):
    s = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 1})
    first = s.wait_event("device.updated")
    s.close()
    assert lw.hub.stream_count() == 0
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 2})          # nobody listening: not kept
    s2 = Sse(lw.open(headers={"Last-Event-ID": first["id"]}))
    s2.wait_event("resync")
    s2.close()


def test_evicted_from_ring_gets_resync(lw):
    lw.hub.ring_size = 2
    keep = lw.stream()
    s = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 1})
    first = s.wait_event("device.updated")
    s.close()
    for b in (2, 3, 4):
        lw.dev.post("/api/v1/device/heartbeat", {"battery": b})
    s2 = Sse(lw.open(headers={"Last-Event-ID": first["id"]}))
    s2.wait_event("resync")
    keep.close(); s2.close()


# ---- caps and cleanup ----
def test_per_account_cap_is_429(lw):
    lw.hub.per_account = 2
    a, b = lw.stream(), lw.stream()
    r = lw.open()
    assert r.status_code == 429 and r.json["error"] == "too_many_streams" and r.json["scope"] == "account"
    a.close()
    c = lw.stream()
    b.close(); c.close()


def test_server_cap_is_429(lw):
    lw.hub.max_streams = 1
    bob_client, _, _ = lw.other_user("bob")
    a = lw.stream()
    r = lw.open(client=bob_client)
    assert r.status_code == 429 and r.json["scope"] == "server"
    a.close()


def test_close_releases_the_stream(lw):
    s = lw.stream()
    assert lw.hub.stream_count(lw.acct.id) == 1
    s.close()
    assert lw.hub.stream_count() == 0


def test_close_before_reading_releases_the_stream(lw):
    r = lw.open()
    assert lw.hub.stream_count() == 1
    r.close()                     # the generator never started: call_on_close still unsubscribes
    assert lw.hub.stream_count() == 0


# ---- data minimisation ----
def test_no_secrets_on_the_stream(lw):
    s = lw.stream()
    qr = _issue(lw)
    dev = DeviceClient(lw.app.test_client(), lw.clock)
    r = dev.register(qr["code"], name="Scan", fcm_token="fcm-SECRET-TOKEN-123456")
    reg = r.json
    dev.post("/api/v1/device/heartbeat", {"battery": 5})
    lw.upload(SAMPLE)
    dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": "x", "direction": "in", "address": "+61498765432", "body": "hush hush", "ts_ms": 1}]})
    lw.client.post("/api/v1/messages", headers=lw.csrf, json={"to": "+61411111111", "text": "outgoing words"})
    s.until(lambda s: s.events("message.new") and s.events("contacts.synced"))
    s.drain(0.3)
    raw = s.raw
    for secret in (reg["device_auth"], reg["push_key_b64"], qr["code"], qr["token"], "fcm-SECRET-TOKEN",
                   "hush hush", "outgoing words", "98765432", "411111111", "Zoë", "Anna", "BEGIN PUBLIC KEY"):
        assert secret not in raw, secret
    s.close()


# ---- hub unit ----
def test_publish_never_raises():
    hub = LiveHub()
    sub, _, _ = hub.subscribe("a")

    def boom():
        raise RuntimeError("x")
    hub.publish("a", "device.updated", boom)            # logged, swallowed
    hub.publish(None, "x", {})
    hub.unsubscribe(sub)


def test_slow_reader_gets_resync_instead_of_unbounded_queue():
    hub = LiveHub(queue_max=3)
    sub, _, _ = hub.subscribe("a")
    for i in range(5):
        hub.publish("a", "job.updated", {"i": i})
    items, resync = sub.wait(0)
    assert resync and len(items) <= 3


def test_job_repo_wrapper_passes_through_and_survives_errors():
    class Inner:
        def set_state(self, *a, **k):
            return True

        def get(self, _):
            raise RuntimeError("db gone")

        def other(self):
            return 42
    hub = LiveHub()
    sub, _, _ = hub.subscribe("a")
    w = LiveJobRepo(Inner(), hub)
    assert w.set_state("j", "sent", 1) is True and w.other() == 42
    hub.unsubscribe(sub)


# ---- Task 39 (Task 49 note): status flips made by sweeps and the doorbell are never silent ----
def test_probe_sweep_flip_to_unreachable_publishes(lw):
    s = lw.stream()
    d = lw.ns.repos.devices.get(lw.dev.device_id)
    lw.ns.repos.devices.record_probe(d.id, int(lw.clock.t) - 120)
    assert lw.ns.devices.sweep_probes(lw.clock.t) == 1
    assert s.until(lambda s: any(f["data"]["status"] == "unreachable" for f in s.events("device.updated")))
    s.close()


def test_offline_sweep_publishes_the_stale_view(lw):
    s = lw.stream()
    lw.clock.t += 10 * 86400                                   # far past 2x the heartbeat interval
    assert lw.ns.devices.sweep_offline(lw.clock.t) == 1
    assert s.until(lambda s: any(f["data"]["status"] == "stale" for f in s.events("device.updated")))
    s.close()


def test_doorbell_unregistered_flag_publishes_and_fails_jobs_live(lw):
    r = lw.client.post("/api/v1/messages", headers=lw.csrf, json={"to": "+61400111222", "text": "hi"})
    jid = r.json["jobs"][0]["id"]
    s = lw.stream()
    d = lw.ns.repos.devices.get(lw.dev.device_id)
    assert lw.ns.doorbell._handle_unregistered(d, d.fcm_token) is True
    assert s.until(lambda s: any(f["data"]["status"] == "unregistered" for f in s.events("device.updated")))
    assert s.until(lambda s: any(f["data"] == {"job_id": jid, "device_id": d.id, "state": "failed"}
                                 for f in s.events("job.updated")))
    s.close()
