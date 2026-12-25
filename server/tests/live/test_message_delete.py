"""Task 55: DELETE /api/v1/messages/{id} (server-side only), tombstones, retention, the message.deleted event."""
import pytest

from .conftest import Sse  # noqa: F401

TS = 1_000_000_000          # the test clock (1_000_000 s) in ms
URL = "/api/v1/messages/"


def up(lw, *items, dev=None):
    r = (dev or lw.dev).post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": i[0], "direction": i[1], "address": "+61412345678", "body": i[2], "sim_subscription_id": 1,
         "ts_ms": TS + (i[3] if len(i) > 3 else 0)} for i in items]})
    assert r.status_code == 200, r.json
    return r.json


def thread(lw):
    return lw.client.get("/api/v1/messages?conversation=0412345678").json["messages"]


def delete(lw, entry_id, body={"confirm": "delete"}, client=None, headers=None):
    return (client or lw.client).delete(URL + entry_id, json=body, headers=headers or lw.csrf)


def send_job(lw, text="out text"):
    r = lw.client.post("/api/v1/messages", headers=lw.csrf, json={"to": "0412345678", "text": text,
                                                                     "device_id": lw.dev.device_id})
    assert r.status_code == 202, r.json
    return r.json["jobs"][0]["id"]


def mid(lw, dmid):
    return lw.ns.repos.messages.get_by_device_msg(lw.dev.device_id, dmid).id


# ---- API matrix ----
def test_delete_stored_message(lw):
    up(lw, ("m1", "in", "hello"), ("m2", "in", "world", 1))
    r = delete(lw, mid(lw, "m1"))
    assert r.status_code == 200 and r.json == {"ok": True}
    assert [m["body"] for m in thread(lw)] == ["world"]
    assert lw.client.get("/api/v1/conversations").json["conversations"][0]["count"] == 1


def test_confirm_required(lw):
    up(lw, ("m1", "in", "hello"))
    for body in ({}, {"confirm": "yes"}, {"confirm": True}, None):
        r = delete(lw, mid(lw, "m1"), body)
        assert r.status_code == 422 and r.json["error"] == "confirmation_required"
    assert len(thread(lw)) == 1


def test_csrf_required(lw):
    up(lw, ("m1", "in", "hello"))
    r = lw.client.delete(URL + mid(lw, "m1"), json={"confirm": "delete"})
    assert r.status_code == 403 and len(thread(lw)) == 1


def test_api_token_cannot_delete(lw):
    up(lw, ("m1", "in", "hello"))
    tok = lw.token(["read", "send"])
    r = lw.app.test_client().delete(URL + mid(lw, "m1"), json={"confirm": "delete"}, headers=tok)
    assert r.status_code in (401, 403) and len(thread(lw)) == 1


def test_unknown_id_and_unauthenticated(lw):
    assert delete(lw, "0" * 32).status_code == 404
    r = lw.app.test_client().delete(URL + "x", json={"confirm": "delete"})
    assert r.status_code in (401, 403)


def test_other_account_gets_404_and_nothing_changes(lw):
    up(lw, ("m1", "in", "hello"))
    j = send_job(lw)
    lw.ns.repos.jobs.set_state(j, "sent", 5)
    bob, bcsrf, _ = lw.other_user("bob")
    for eid in (mid(lw, "m1"), j):
        r = delete(lw, eid, client=bob, headers=bcsrf)
        assert r.status_code == 404 and r.json["error"] == "not_found"
    assert len(thread(lw)) == 2
    assert not lw.ns.repos.messages.is_tombstoned(lw.dev.device_id, "m1")


@pytest.mark.parametrize("state", ["queued", "leased"])
def test_active_job_not_deletable(lw, state):
    j = send_job(lw)
    if state == "leased":
        lw.ns.repos.jobs.set_state(j, "leased", 5)
    r = delete(lw, j)
    assert r.status_code == 409 and r.json["error"] == "not_deletable"
    assert lw.ns.repos.jobs.get(j) is not None


@pytest.mark.parametrize("state", ["sent", "delivered", "failed", "expired", "unknown"])
def test_terminal_job_deletable(lw, state):
    j = send_job(lw)
    lw.ns.repos.jobs.set_state(j, state, 5)
    assert delete(lw, j).status_code == 200
    assert lw.ns.repos.jobs.get(j) is None
    assert thread(lw) == []
    assert lw.client.get("/api/v1/conversations").json["conversations"] == []


def test_double_delete_is_404(lw):
    up(lw, ("m1", "in", "hello"))
    m = mid(lw, "m1")
    assert delete(lw, m).status_code == 200
    assert delete(lw, m).status_code == 404


def test_audit_entry_has_no_content(lw):
    up(lw, ("m1", "in", "SECRET-BODY"))
    delete(lw, mid(lw, "m1"))
    ents = lw.ns.services.audit.list(limit=50)
    mine = [e for e in ents if e["action"] == "message.delete"]
    assert len(mine) == 1 and "SECRET-BODY" not in str(mine) and "412345678" not in str(mine)


# ---- tombstones ----
def test_reupload_of_deleted_message_is_ignored(lw):
    up(lw, ("m1", "in", "hello"), ("m2", "out", "other text", 100_000_000))
    delete(lw, mid(lw, "m1"))
    r = up(lw, ("m1", "in", "hello"), ("m3", "in", "new", 5))
    assert r["stored"] == 1 and r["acked"] == ["m1", "m3"]          # still acked, so the phone stops retrying
    assert sorted(m["body"] for m in thread(lw)) == ["new", "other text"]
    assert lw.ns.repos.messages.get_by_device_msg(lw.dev.device_id, "m1") is None


def test_tombstone_holds_no_content(lw):
    up(lw, ("m1", "in", "hello"))
    delete(lw, mid(lw, "m1"))
    from smsgw.db import schema as s
    with lw.ns.repos.messages.engine.connect() as c:
        rows = c.execute(s.message_tombstones.select()).all()
    assert len(rows) == 1 and rows[0].kind == "msg" and rows[0].device_msg_id == "m1"
    assert rows[0].body_blind is None and rows[0].address_blind is None


def test_deleted_job_with_matched_upload_stays_gone(lw):
    j = send_job(lw, "out text")
    up(lw, ("o1", "out", "out text"))                                # matched to the job, not stored
    assert lw.ns.repos.jobs.get(j).matched_device_msg_id == "o1"
    lw.ns.repos.jobs.set_state(j, "sent", 5)
    assert delete(lw, j).status_code == 200
    up(lw, ("o1", "out", "out text"))
    assert thread(lw) == []


def test_deleted_job_upload_arriving_later_is_ignored(lw):
    j = send_job(lw, "out text")
    lw.ns.repos.jobs.set_state(j, "failed", 5)
    delete(lw, j)
    r = up(lw, ("o9", "out", "out text", 30_000))
    assert r["stored"] == 0 and thread(lw) == []
    up(lw, ("o9", "out", "out text", 30_000))                        # the same key again: still ignored
    assert thread(lw) == []
    up(lw, ("o10", "out", "a different text", 30_000))               # other text is not
    assert [m["body"] for m in thread(lw)] == ["a different text"]


def test_deleted_job_tombstone_absorbs_one_upload_only(lw):
    j = send_job(lw, "same")
    lw.ns.repos.jobs.set_state(j, "sent", 5)
    delete(lw, j)
    up(lw, ("o1", "out", "same", 1000), ("o2", "out", "same", 2000))
    assert [m["body"] for m in thread(lw)] == ["same"]


def test_deleted_job_also_removes_its_stored_duplicate_upload(lw):
    # an upload stored before the job existed in the merged view (pre-task-53 rows): hidden duplicate must not surface
    up(lw, ("o1", "out", "dup text"))
    j = send_job(lw, "dup text")
    assert [m["id"] for m in thread(lw)] == [j]
    lw.ns.repos.jobs.set_state(j, "sent", 5)
    assert delete(lw, j).status_code == 200
    assert thread(lw) == []
    up(lw, ("o1", "out", "dup text"))
    assert thread(lw) == []


# ---- retention ----
def _tombs(lw):
    from smsgw.db import schema as s
    with lw.ns.repos.messages.engine.connect() as c:
        return c.execute(s.message_tombstones.select()).all()


def test_tombstones_removed_with_device(lw):
    up(lw, ("m1", "in", "hello"))
    j = send_job(lw)
    lw.ns.repos.jobs.set_state(j, "sent", 5)
    delete(lw, mid(lw, "m1"))
    delete(lw, j)
    assert len(_tombs(lw)) == 2
    assert lw.client.delete(f"/api/v1/devices/{lw.dev.device_id}", json={"confirm": "remove"},
                            headers=lw.csrf).status_code == 200
    assert _tombs(lw) == []


def test_tombstones_removed_with_account(lw):
    up(lw, ("m1", "in", "hello"))
    delete(lw, mid(lw, "m1"))
    assert len(_tombs(lw)) == 1
    lw.ns.repos.accounts.delete(lw.acct.id)
    assert _tombs(lw) == []


# ---- live event ----
def test_message_deleted_event_has_ids_only(lw):
    up(lw, ("m1", "in", "SECRET-BODY"))
    j = send_job(lw)
    lw.ns.repos.jobs.set_state(j, "sent", 5)
    s = lw.stream()
    m = mid(lw, "m1")
    delete(lw, m)
    ev = s.wait_event("message.deleted")
    assert ev["data"] == {"id": m, "device_id": lw.dev.device_id}
    delete(lw, j)
    assert s.until(lambda s: len(s.events("message.deleted")) == 2)
    assert s.events("message.deleted")[-1]["data"] == {"id": j, "device_id": lw.dev.device_id, "job_id": j}
    assert "SECRET" not in s.raw and "412345678" not in s.raw
    s.close()
