"""Task 61: every change the Conversations page shows is announced on the event stream, with ids and keys only (no numbers, bodies
or names), and only when something really changed (new rows, not duplicates; unread -> read)."""
from contacts.conftest import SAMPLE

ANN = "+61412345678"


def _msg(i, body="SECRET BODY", address=ANN, direction="in", ts=1_700_000_000_000):
    return {"device_msg_id": i, "direction": direction, "address": address, "body": body, "sim_subscription_id": 1, "ts_ms": ts}


def _upload(lw, msgs):
    r = lw.dev.post("/api/v1/device/messages", {"messages": msgs})
    assert r.status_code == 200, r.json
    return r


def test_batch_publishes_one_message_new_for_the_new_rows_only(lw):
    s = lw.stream()
    _upload(lw, [_msg("a1", ts=1_700_000_000_001), _msg("a2", ts=1_700_000_000_002), _msg("a3", ts=1_700_000_000_003)])
    ev = s.wait_event("message.new")
    assert ev["data"]["count"] == 3 and len(ev["data"]["message_ids"]) == 3
    n = len(s.events("message.new"))
    _upload(lw, [_msg("a1", ts=1_700_000_000_001), _msg("a2", ts=1_700_000_000_002)])      # a re-upload: all duplicates
    s.drain(0.4)
    assert len(s.events("message.new")) == n
    _upload(lw, [_msg("a2", ts=1_700_000_000_002), _msg("a4", ts=1_700_000_000_004)])      # one new among duplicates
    assert s.until(lambda s: len(s.events("message.new")) == n + 1)
    assert s.events("message.new")[-1]["data"]["count"] == 1
    assert "SECRET BODY" not in s.raw and "412345678" not in s.raw
    s.close()


def test_a_burst_of_batches_publishes_each_batch(lw):
    s = lw.stream()
    for k in range(5):
        _upload(lw, [_msg(f"b{k}-{j}", address=f"+6141000000{j}", ts=1_700_000_100_000 + k * 10 + j) for j in range(3)])
    assert s.until(lambda s: sum(f["data"]["count"] for f in s.events("message.new")) == 15)
    s.close()


def test_mark_read_publishes_only_when_something_was_unread(lw):
    import time
    now_ms = int(lw.clock.t * 1000)
    _upload(lw, [_msg("r1", ts=now_ms - 1000)])
    s = lw.stream()
    assert lw.client.post("/api/v1/conversations/read", headers=lw.csrf, json={"address": ANN}).status_code == 200
    ev = s.wait_event("conversation.updated")
    assert ev["data"] == {"reason": "read"}
    n = len(s.events("conversation.updated"))
    assert lw.client.post("/api/v1/conversations/read", headers=lw.csrf, json={"address": ANN}).status_code == 200
    s.drain(0.4)
    assert len(s.events("conversation.updated")) == n
    s.close()


def test_star_delete_and_bulk_delete_publish_ids_only(lw):
    _upload(lw, [_msg("s1", ts=1_700_000_000_001), _msg("s2", ts=1_700_000_000_002), _msg("s3", ts=1_700_000_000_003)])
    items = lw.client.get("/api/v1/messages?conversation=%2B61412345678").json["messages"]
    one, two = items[0]["id"], items[1]["id"]
    s = lw.stream()
    assert lw.client.put(f"/api/v1/messages/{one}/star", headers=lw.csrf).status_code == 200
    ev = s.wait_event("conversation.updated")
    assert ev["data"]["reason"] == "starred" and ev["data"]["id"] == one and ev["data"]["starred"] is True
    assert lw.client.delete(f"/api/v1/messages/{two}", headers=lw.csrf, json={"confirm": "delete"}).status_code == 200
    ev = s.wait_event("message.deleted")
    assert ev["data"]["id"] == two
    r = lw.client.post("/api/v1/conversations/delete", headers=lw.csrf, json={"address": ANN, "scope": "all", "confirm": "delete"})
    assert r.status_code == 200, r.json
    assert s.until(lambda s: any(f["data"].get("reason") == "deleted" for f in s.events("conversation.updated")))
    assert "SECRET BODY" not in s.raw and "412345678" not in s.raw
    s.close()


def test_forgetting_contacts_publishes_contacts_changed_without_names(lw):
    assert lw.upload(SAMPLE).status_code == 200
    s = lw.stream()
    r = lw.client.delete(f"/api/v1/devices/{lw.dev.device_id}/contacts", headers=lw.csrf, json={"confirm": "forget"})
    assert r.status_code == 200, r.json
    ev = s.wait_event("contacts.changed")
    assert ev["data"] == {"reason": "forgotten", "device_id": lw.dev.device_id}
    assert "Anna" not in s.raw
    s.close()
