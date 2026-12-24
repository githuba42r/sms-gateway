"""Task 43: removing a device = confirm, best-effort `unpair` doorbell FIRST, then delete (never blocked by push trouble)."""
import json

import pytest
from sqlalchemy import select

from smsgw.crypto.doorbell import open_doorbell
from smsgw.db import schema as sch

from contacts.conftest import World, c


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def url(w, dev=None):
    return f"/api/v1/devices/{(dev or w.dev).device_id}"


def rm(w, dev=None, confirm="remove", **kw):
    return w.client.delete(url(w, dev), headers=w.csrf, json={"confirm": confirm}, **kw)


def count(w, table):
    with w.ns.engine.connect() as conn:
        return len(conn.execute(select(table)).all())


# ---- confirmation ----
def test_session_must_confirm_with_remove(w):
    r = w.client.delete(url(w), headers=w.csrf)
    assert r.status_code == 422 and r.json["error"] == "confirmation_required"
    assert w.client.delete(url(w), headers=w.csrf, json={"confirm": "yes"}).status_code == 422
    assert w.client.delete(url(w), headers=w.csrf, json={"confirm": "forget"}).status_code == 422
    assert w.ns.repos.devices.get(w.dev.device_id) is not None and w.fcm.calls == []   # nothing rung, nothing deleted
    assert w.client.delete(url(w) + "?confirm=remove", headers=w.csrf).status_code == 200


def test_token_callers_may_send_the_same_confirm_field(w):
    h = w.token(["send"])
    t = w.app.test_client()
    assert t.delete(url(w), headers=h, json={"confirm": "nope"}).status_code == 422     # a wrong value is never ignored
    r = t.delete(url(w), headers=h, json={"confirm": "remove"})
    assert r.status_code == 200 and r.json["ok"] is True and "phone_notified" in r.json


def test_token_without_confirm_keeps_working(w):
    r = w.app.test_client().delete(url(w), headers=w.token(["send"]))
    assert r.status_code == 200 and r.json["ok"] is True


def test_needs_csrf_and_ownership(w):
    assert w.client.delete(url(w), json={"confirm": "remove"}).status_code == 403
    cl, csrf, bdev = w.other_user()
    assert cl.delete(url(w), headers=csrf, json={"confirm": "remove"}).status_code == 404
    assert w.ns.repos.devices.get(w.dev.device_id) is not None


# ---- ordering + phone_notified ----
def test_unpair_doorbell_is_rung_before_the_row_is_deleted(w):
    events = []
    real_ring, real_delete = w.ns.doorbell.ring, w.ns.repos.devices.delete

    def ring(device, type, push_id):
        events.append(("ring", type, w.ns.repos.devices.get(device.id) is not None))
        return real_ring(device, type, push_id)

    def delete(device_id):
        events.append(("delete",))
        return real_delete(device_id)
    w.ns.doorbell.ring, w.ns.repos.devices.delete = ring, delete
    r = rm(w)
    assert r.status_code == 200
    assert events == [("ring", "unpair", True), ("delete",)]
    assert r.json == {"ok": True, "phone_notified": True}
    assert w.ns.repos.devices.get(w.dev.device_id) is None


def test_the_phone_gets_a_sealed_unpair_doorbell(w):
    rm(w)
    assert len(w.fcm.calls) == 1
    msg = open_doorbell(w.dev.push_key, w.fcm.data())
    assert msg["type"] == "unpair" and msg["v"] == 1 and msg["server_url"] == "https://sms.example.com"
    assert set(msg) == {"v", "type", "server_url", "push_id", "challenge_key"}
    assert msg["push_id"].startswith("unpair-")


def test_push_failure_still_removes_and_says_so(w):
    w.fcm.status = 500
    r = rm(w)
    assert r.status_code == 200 and r.json == {"ok": True, "phone_notified": False, "reason": "push_failed"}
    assert len(w.fcm.calls) == 1                                  # NO retries
    assert w.ns.repos.devices.get(w.dev.device_id) is None


def test_ring_exception_still_removes(w):
    def boom(*a):
        raise RuntimeError("fcm exploded")
    w.ns.doorbell.ring = boom
    r = rm(w)
    assert r.status_code == 200 and r.json["phone_notified"] is False and r.json["reason"] == "push_failed"
    assert w.ns.repos.devices.get(w.dev.device_id) is None


def test_slow_push_is_abandoned_after_the_timeout(w):
    import threading
    import time
    from smsgw import devices as dv
    stop = threading.Event()

    def slow(*a):
        stop.wait(5)
    w.ns.doorbell.ring = slow
    old = dv.REMOVE_PUSH_TIMEOUT_S
    dv.REMOVE_PUSH_TIMEOUT_S = 0.2
    try:
        t0 = time.time()
        r = rm(w)
    finally:
        dv.REMOVE_PUSH_TIMEOUT_S = old
        stop.set()
    assert time.time() - t0 < 3
    assert r.status_code == 200 and r.json["reason"] == "push_failed"
    assert w.ns.repos.devices.get(w.dev.device_id) is None


def test_fcm_unconfigured_reason(tmp_path):
    w = World(tmp_path, settings={"fcm_service_account": None})
    r = rm(w)
    assert r.status_code == 200 and r.json == {"ok": True, "phone_notified": False, "reason": "fcm_unconfigured"}
    assert w.ns.repos.devices.get(w.dev.device_id) is None


@pytest.mark.parametrize("mutate", ["no_token", "blocked"])
def test_not_pushable_reason(w, mutate):
    if mutate == "no_token":
        w.ns.repos.devices.update_fcm_token(w.dev.device_id, None)
    else:
        w.ns.repos.devices.update_status(w.dev.device_id, "blocked")
    r = rm(w)
    assert r.status_code == 200 and r.json == {"ok": True, "phone_notified": False, "reason": "not_pushable"}
    assert w.fcm.calls == [] and w.ns.repos.devices.get(w.dev.device_id) is None


def test_fcm_unregistered_answer_is_not_pushable_and_still_removes(w, monkeypatch):
    def unregistered(self, url, headers, body):
        self.calls.append((url, headers, body))
        return 404, {"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}
    monkeypatch.setattr(type(w.fcm), "__call__", unregistered)
    r = rm(w)
    assert r.status_code == 200 and r.json["phone_notified"] is False and r.json["reason"] == "not_pushable"
    assert w.ns.repos.devices.get(w.dev.device_id) is None


# ---- cascade + audit ----
def test_removal_cascades_and_keeps_the_audit(w):
    d2 = w.more_device()
    w.upload([c("1", "Zed", "0412345678")])
    w.upload([c("1", "Other", "0412345679")], dev=d2)
    w.client.put("/api/v1/account/default-device", json={"device_id": w.dev.device_id}, headers=w.csrf)
    w.client.post("/api/v1/messages", headers=w.csrf, json={"to": "+61400000001", "text": "hi"})
    assert count(w, sch.contacts) == 2 and count(w, sch.jobs) == 1
    assert rm(w).status_code == 200
    assert count(w, sch.contacts) == 1 and count(w, sch.jobs) == 0 and count(w, sch.contact_syncs) == 1
    assert w.ns.repos.accounts.get(w.acct.id).default_device_id == d2.device_id     # promoted (task 49)
    assert w.ns.repos.devices.get(d2.device_id) is not None            # siblings untouched
    ent = w.ns.services.audit.list(action="device.remove")
    assert len(ent) == 1 and ent[0]["target_id"] == w.dev.device_id and ent[0]["detail"] == "phone_notified=true"
    assert "Zed" not in json.dumps(ent)


def test_audit_records_a_failed_notification(w):
    w.fcm.status = 500
    rm(w)
    ent = w.ns.services.audit.list(action="device.remove")
    assert ent[0]["detail"] == "phone_notified=false reason=push_failed"


def test_removed_device_is_gone_from_the_list_and_cannot_be_removed_twice(w):
    rm(w)
    assert w.client.get("/api/v1/devices").json["devices"] == []
    assert rm(w).status_code == 404


def test_admin_cannot_use_the_user_route(w):
    r = w.admin.delete(url(w), headers=w.acsrf, json={"confirm": "remove"})
    assert r.status_code == 403 and w.ns.repos.devices.get(w.dev.device_id) is not None


# ---- hard delete for every status (Task 43 addition) ----
@pytest.mark.parametrize("status", ["active", "unreachable", "unregistered", "revoked", "blocked", "disabled", "pending"])
def test_remove_hard_deletes_the_row_for_every_status(w, status):
    w.ns.repos.devices.update_status(w.dev.device_id, status)
    r = rm(w)
    assert r.status_code == 200 and r.json["ok"] is True
    assert w.ns.repos.devices.get(w.dev.device_id) is None
    assert count(w, sch.devices) == 0 and count(w, sch.sims) == 0
    assert w.client.get("/api/v1/devices").json["devices"] == []


def test_bound_api_tokens_are_removed_with_the_device(w):
    h = w.token(["send"], device_id=w.dev.device_id)
    w.token(["read"])                                  # an unbound token survives
    before = count(w, sch.api_tokens)
    assert rm(w).status_code == 200
    assert count(w, sch.api_tokens) == before - 1
    assert w.app.test_client().get("/api/v1/devices", headers=h).status_code == 401
