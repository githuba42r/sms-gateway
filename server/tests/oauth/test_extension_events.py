"""Spec 2026-12-26-extension-oauth-design.md §8.2: an extension token may open GET /api/v1/events and receives ONLY
contacts.synced and contacts.changed (filtered in the subscriber: at replay and at dispatch), with the key proof checked at
connect, the normal stream caps, and revocation ending the stream."""
import pytest

from contacts.conftest import SAMPLE
from live.conftest import Sse
from smsgw.live import EXTENSION_EVENTS, LiveHub

ALLOWED = {"contacts.synced", "contacts.changed"}
OTHERS = ("message.new", "message.updated", "conversation.updated", "job.updated", "device.updated", "device.paired",
          "device.removed", "pairing.expired", "resync", "some.future.event")


@pytest.fixture
def hub(w):
    h = w.ns.live
    h.keepalive_s, h.tick_s, h.recheck_s = 0.25, 0.02, 0.1
    yield h
    h.close_all()


def _open(ext, path="/api/v1/events", **kw):
    r = ext.call("GET", path, buffered=False, **kw)
    assert r.status_code == 200, r.get_json(silent=True)
    s = Sse(r)
    assert s.until(lambda s: s.frames), "no greeting"
    return s


def _web(w):
    r = w.client.get("/api/v1/events", buffered=False)
    assert r.status_code == 200
    s = Sse(r)
    assert s.until(lambda s: s.frames)
    return s


def _emit_everything_else(w, hub):
    for name in OTHERS:
        hub.publish(w.acct.id, name, {"probe": name})
    w.dev.post("/api/v1/device/heartbeat", {"battery": 42})                          # device.updated (real producer)
    r = w.client.post("/api/v1/messages", headers=w.csrf, json={"to": "+61412345678", "text": "hello"})
    assert r.status_code == 202, r.json                                               # job.updated (real producer)


def _types(s):
    return {f["event"] for f in s.frames if f["event"]}


def test_only_the_two_contacts_events_reach_an_extension_stream(w, ext, hub):
    ext.register()
    web = _web(w)
    s = _open(ext)
    _emit_everything_else(w, hub)
    assert w.upload(SAMPLE).status_code == 200                                        # contacts.synced
    _emit_everything_else(w, hub)
    r = w.client.delete("/api/v1/contacts", headers=w.csrf, json={"confirm": "forget"})
    assert r.status_code == 200                                                       # contacts.changed
    _emit_everything_else(w, hub)
    assert s.until(lambda s: ALLOWED <= _types(s)), s.raw
    s.drain(0.5)
    assert _types(s) == ALLOWED, _types(s)
    synced = s.events("contacts.synced")[0]["data"]
    assert synced == {"device_id": w.dev.device_id, "last_complete_ts": int(w.clock.t), "count": 3}
    assert s.events("contacts.changed")[0]["data"] == {"reason": "forgotten"}
    for name in OTHERS + ("ping",):
        assert f"event: {name}\n" not in s.raw, name                                   # not even a ping
    assert "probe" not in s.raw and "Zo" not in s.raw and "hello" not in s.raw
    # the same events DID reach the account's ordinary (web) stream
    assert web.until(lambda x: {"device.updated", "job.updated", "message.new"} <= _types(x)), _types(web)
    s.close()
    web.close()


def test_replay_after_reconnect_is_filtered_too(w, ext, hub):
    ext.register()
    web = _web(w)                                       # keeps the account listening, so events go into the ring
    start = hub.current_id()
    _emit_everything_else(w, hub)
    assert w.upload(SAMPLE).status_code == 200
    _emit_everything_else(w, hub)
    s = _open(ext, extra={"Last-Event-ID": start})
    s.drain(0.4)
    assert _types(s) == {"contacts.synced"}, s.raw
    s.close()
    web.close()


def test_resync_is_sent_as_contacts_changed(w, ext, hub):
    ext.register()
    s = _open(ext, extra={"Last-Event-ID": "00000000-1"})          # an id of another process: resync needed
    ev = s.wait_event("contacts.changed")
    assert ev["data"] == {"reason": "resync"}
    assert "event: resync" not in s.raw
    s.close()


def test_keepalives_are_comments_only(w, ext, hub):
    ext.register()
    s = _open(ext)
    assert s.until(lambda s: any("keepalive" in f["comments"] for f in s.frames), 2.0)
    assert "event:" not in s.raw
    s.close()


def test_revoking_the_token_ends_the_stream(w, ext, hub):
    ext.register()
    s = _open(ext)
    r = w.client.delete(f"/api/v1/tokens/{ext.token_id}", headers=w.csrf)
    assert r.status_code in (200, 204), r.get_json(silent=True)
    assert s.ended(3.0)
    assert hub.stream_count() == 0


def test_the_key_proof_is_checked_at_connect(w, ext, hub):
    ext.register()
    assert ext.call("GET", "/api/v1/events", proof=False).json == {"error": "key_proof_required"}
    assert ext.call("GET", "/api/v1/events", ts=int(w.clock.t) - 1000).json == {"error": "key_proof_skew"}
    r = ext.call("GET", "/api/v1/events", extra={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json == {"error": "extension_token_origin"}
    other = type(ext)(w)                                  # a valid signature, but by another key
    h = {"Authorization": "Bearer " + ext.token, **other.sign("GET", "/api/v1/events")}
    assert w.app.test_client().get("/api/v1/events", headers=h).json == {"error": "key_proof_invalid"}
    assert hub.stream_count() == 0
    s = _open(ext, extra={"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"})
    s.close()


def test_the_signed_query_string_is_part_of_the_proof(w, ext, hub):
    ext.register()
    s = _open(ext, path="/api/v1/events?last_event_id=00000000-1")
    assert s.wait_event("contacts.changed")["data"] == {"reason": "resync"}
    s.close()
    bad = dict(ext.sign("GET", "/api/v1/events"), Authorization="Bearer " + ext.token)
    r = w.app.test_client().get("/api/v1/events?last_event_id=x", headers=bad)
    assert r.json == {"error": "key_proof_invalid"}


def test_per_account_and_per_ip_caps_apply(w, ext, hub):
    ext.register()
    hub.per_account = 1
    web = _web(w)
    r = ext.call("GET", "/api/v1/events", buffered=False)
    assert r.status_code == 429 and r.json == {"error": "too_many_streams", "scope": "account"}
    web.close()
    hub.per_account, hub.per_ip = 6, 1
    s = _open(ext)
    r = ext.call("GET", "/api/v1/events", buffered=False)
    assert r.status_code == 429 and r.json["scope"] == "ip"
    s.close()


def test_hub_filter_unit():
    hub = LiveHub(tick_s=0.01)
    sub, _, _ = hub.subscribe("a" * 32, only_events=EXTENSION_EVENTS)
    full, _, _ = hub.subscribe("a" * 32, ip="other")
    for name in OTHERS:
        hub.publish("a" * 32, name, {"x": 1})
    hub.publish("a" * 32, "contacts.changed", {"reason": "forgotten"})
    items, _ = sub.wait(0.01)
    assert [e.event for e in items] == ["contacts.changed"]
    items, _ = full.wait(0.01)
    assert len(items) == len(OTHERS) + 1
    assert EXTENSION_EVENTS == frozenset(ALLOWED)
