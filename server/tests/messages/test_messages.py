import base64
import json
import logging

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from smsgw.db import schema as s
from smsgw.db.repos import Device
from smsgw.messages import InboundItem, MessageError

from .conftest import auth

DAY_MS = 86_400_000


def item(mid="m1", direction="in", address="0412345678", body="hello", sim=5, ts=1_000_000_000):
    return InboundItem(mid, direction, address, body, sim, ts)


def raw(mid="m1", **kw):
    d = {"device_msg_id": mid, "direction": "in", "address": "0412345678", "body": "hello",
         "sim_subscription_id": 5, "ts_ms": 1_000_000_000}
    d.update(kw)
    return d


def post(client, dsign, msgs_):
    body = json.dumps({"messages": msgs_}).encode()
    return client.post("/api/v1/device/messages", data=body,
                       headers=dsign("/api/v1/device/messages", body))


def test_ingest_dedupes_by_device_msg_id(msgs, device, events):
    r1 = msgs.ingest(device, [item("a"), item("b")])
    assert (r1.stored, r1.duplicates) == (2, 0)
    r2 = msgs.ingest(device, [item("a"), item("c")])
    assert (r2.stored, r2.duplicates) == (1, 1)
    assert [e for e, _ in events.events].count("message.received") == 3


def test_ingest_event_payload_and_no_event_for_out(msgs, device, account, events, repos):
    msgs.ingest(device, [item("o", direction="out"), item("i")])
    assert len(events.events) == 1
    ev, p = events.events[0]
    mid = repos.messages.get_by_device_msg(device.id, "i").id
    assert ev == "message.received"
    assert p == {"message_id": mid, "account_id": account.id, "device_id": device.id,
                 "sim_subscription_id": 5}


def test_stored_body_is_ciphertext_in_db(msgs, device, repos, services):
    msgs.ingest(device, [item(body="top secret body")])
    with repos.messages.engine.connect() as c:
        row = c.execute(select(s.messages)).first()
    assert b"top secret body" not in bytes(row.body_enc)
    assert b"0412345678" not in bytes(row.address_enc) and b"61412345678" not in bytes(row.address_enc)
    assert services.crypto.decrypt(bytes(row.body_enc), row.id.encode()) == b"top secret body"
    assert services.crypto.decrypt(bytes(row.address_enc), row.id.encode()) == b"+61412345678"


def test_conversation_lookup_uses_blind_index(msgs, device, account, repos, services):
    msgs.ingest(device, [item("a", address="0412 345 678"), item("b", address="0499999999")])
    blind = services.crypto.blind_index(account.id, "+61412345678")
    assert [m.device_msg_id for m in repos.messages.list_conversation(account.id, blind)] == ["a"]


def test_missing_device_is_not_a_duplicate(msgs, account):
    ghost = Device(id="ghost", account_id=account.id, name="x")
    with pytest.raises(IntegrityError):
        msgs.ingest(ghost, [item()])


def test_short_code_in_accepted_out_rejected(client, dsign, msgs, device, account, repos, services):
    assert post(client, dsign, [raw("sc", address="1987")]).status_code == 200
    assert post(client, dsign, [raw("sc2", direction="out", address="1987")]).status_code == 422
    blind = services.crypto.blind_index(account.id, "1987")
    assert len(repos.messages.list_conversation(account.id, blind)) == 1


def test_conversation_lookup_by_short_code_and_sender_id(client, msgs, device, token):
    msgs.ingest(device, [item("a", address="1987", body="code"), item("b", address="TELSTRA", body="tel")])
    for q, body in (("1987", "code"), ("TELSTRA", "tel"), ("telstra", "tel")):
        j = client.get(f"/api/v1/messages?conversation={q}", headers=auth(token)).get_json()
        assert [m["body"] for m in j["messages"]] == [body]
    assert client.get("/api/v1/messages?conversation=", headers=auth(token)).status_code == 200


def test_mixed_batch_stores_nothing(client, dsign, repos, device):
    r = post(client, dsign, [raw("good"), raw("bad", direction="x")])
    assert r.status_code == 422
    assert repos.messages.get_by_device_msg(device.id, "good") is None


def test_bad_cursor_overflow_is_400(client, token):
    import base64
    c = base64.urlsafe_b64encode(f"{2**70}:abc".encode()).decode()
    assert client.get(f"/api/v1/messages?after={c}", headers=auth(token)).status_code == 400


def test_query_too_long(client, token):
    assert client.get("/api/v1/search?q=" + "a" * 201, headers=auth(token)).status_code == 400


def test_conversations_truncated_flag(client, msgs, device, token, monkeypatch):
    import smsgw.messages as m
    monkeypatch.setattr(m, "CONVERSATIONS_LIMIT", 2)
    msgs.ingest(device, [item(f"m{i}", address=f"04123456{i:02d}", ts=i) for i in range(10, 13)])
    j = client.get("/api/v1/conversations", headers=auth(token)).get_json()
    assert len(j["conversations"]) == 2 and j["truncated"] is True


def test_search_scan_limit_truncates(client, msgs, device, token, clock, monkeypatch):
    import smsgw.messages as m
    monkeypatch.setattr(m, "SEARCH_SCAN_LIMIT", 3)
    now_ms = int(clock.t * 1000)
    msgs.ingest(device, [item(f"m{i}", body="x", ts=now_ms - i) for i in range(5)])
    assert client.get("/api/v1/search?q=x", headers=auth(token)).get_json()["truncated"] is True


def test_search_skips_corrupt_row(client, msgs, device, token, clock, repos):
    from sqlalchemy import update
    now_ms = int(clock.t * 1000)
    msgs.ingest(device, [item("a", body="needle", ts=now_ms), item("b", body="needle", ts=now_ms - 1)])
    with repos.messages.engine.begin() as c:
        c.execute(update(s.messages).where(s.messages.c.device_msg_id == "b").values(body_enc=b"garbage"))
    j = client.get("/api/v1/search?q=needle", headers=auth(token))
    assert j.status_code == 200
    j = j.get_json()
    assert len(j["results"]) == 1 and j["skipped"] == 1 and j["truncated"] is True


def test_search_isolated_between_accounts(client, msgs, device, repos, services):
    msgs.ingest(device, [item("a", body="needle", ts=int(1_000_000 * 1000))])
    bob = repos.accounts.create("bob", status="active", now=1)
    t = services.tokens.issue_token(bob.id, {"read"}, None, "r")
    assert client.get("/api/v1/search?q=needle", headers=auth(t)).get_json()["results"] == []


def test_resync_restricted_token_other_device(client, repos, account, device, services, bell):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="B", created_ts=1))
    t = services.tokens.issue_token(account.id, {"send"}, "dev1", "r")
    assert client.post("/api/v1/devices/dev2/resync", headers=auth(t)).status_code in (403, 404)
    assert bell.rings == []


def test_alphanumeric_sender_allowed_in_not_out(msgs, device, account, repos, services):
    msgs.ingest(device, [item("t", address="TELSTRA")])
    blind = services.crypto.blind_index(account.id, "telstra")
    [m] = repos.messages.list_conversation(account.id, blind)
    assert services.crypto.decrypt(m.address_enc, m.id.encode()) == b"TELSTRA"
    with pytest.raises(MessageError):
        msgs.ingest(device, [item("u", direction="out", address="TELSTRA")])


@pytest.mark.parametrize("bad", [
    {"device_msg_id": ""}, {"device_msg_id": "x" * 129}, {"direction": "sideways"},
    {"body": "x" * 5001}, {"body": 5}, {"ts_ms": "now"}, {"ts_ms": True}, {"address": "bad\x00id"},
    {"address": "x" * 65}, {"address": ""}, {"ts_ms": 2 ** 53 + 1}, {"ts_ms": 2 ** 80},
    {"sim_subscription_id": 2 ** 31}])
def test_validation_rejects(client, dsign, bad):
    r = post(client, dsign, [raw(**bad)])
    assert r.status_code == 422


def test_too_many_items_rejected(client, dsign):
    assert post(client, dsign, [raw(f"m{i}") for i in range(101)]).status_code == 422
    assert post(client, dsign, [raw(f"m{i}") for i in range(100)]).status_code == 200


def test_post_messages_acks_stored_and_known(client, dsign):
    r = post(client, dsign, [raw("a"), raw("b")])
    assert r.get_json() == {"stored": 2, "duplicates": 0, "matched": 0, "acked": ["a", "b"]}
    r = post(client, dsign, [raw("a"), raw("c")])
    assert r.get_json() == {"stored": 1, "duplicates": 1, "matched": 0, "acked": ["a", "c"]}


def test_post_messages_requires_device_auth(client):
    assert client.post("/api/v1/device/messages", json={"messages": []}).status_code == 401


def test_list_messages_decrypted_and_cursor_stable_with_equal_ts(client, msgs, device, token):
    msgs.ingest(device, [item(f"m{i}", ts=5000, body=f"b{i}") for i in range(5)]
                + [item("z", ts=6000, body="late", address="0499999999")])
    seen, cursor = [], None
    for _ in range(10):
        q = "/api/v1/messages?conversation=0412345678&limit=2" + (f"&after={cursor}" if cursor else "")
        j = client.get(q, headers=auth(token)).get_json()
        seen += [m["body"] for m in j["messages"]]
        cursor = j["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == [f"b{i}" for i in range(5)] and len(seen) == 5
    j = client.get("/api/v1/messages?limit=200", headers=auth(token)).get_json()
    ids = [(m["ts_ms"], m["id"]) for m in j["messages"]]
    assert ids == sorted(ids) and len(ids) == 6 and j["next_cursor"] is None
    m = j["messages"][0]
    assert set(m) == {"id", "device_id", "direction", "address", "body", "sim_subscription_id", "ts_ms", "starred"}
    assert m["address"] == "+61412345678"


def test_list_messages_validation_and_scope(client, services, account, token):
    h = auth(token)
    assert client.get("/api/v1/messages?after=%%%", headers=h).status_code == 400
    assert client.get("/api/v1/messages?limit=abc", headers=h).status_code == 400
    assert client.get("/api/v1/messages?conversation=bad%00id", headers=h).status_code == 400
    send_only = services.tokens.issue_token(account.id, {"send"}, None, "s")
    assert client.get("/api/v1/messages", headers=auth(send_only)).status_code == 403
    assert client.get("/api/v1/messages").status_code == 401


def test_limit_capped_at_200(client, msgs, device, token):
    msgs.ingest(device, [item(f"m{i}", ts=i) for i in range(5)])
    assert len(client.get("/api/v1/messages?limit=100000", headers=auth(token)).get_json()["messages"]) == 5


def test_device_restricted_token_sees_only_its_device(client, msgs, device, repos, account, services):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="B", created_ts=1))
    other = repos.devices.get("dev2")
    msgs.ingest(device, [item("a", body="mine")])
    msgs.ingest(other, [item("b", body="theirs")])
    t = services.tokens.issue_token(account.id, {"read"}, "dev1", "r")
    j = client.get("/api/v1/messages", headers=auth(t)).get_json()
    assert [m["body"] for m in j["messages"]] == ["mine"]
    assert client.get("/api/v1/messages?device_id=dev2", headers=auth(t)).status_code == 403
    assert [c["address"] for c in client.get("/api/v1/conversations", headers=auth(t)).get_json()["conversations"]] == ["+61412345678"]
    r = client.get("/api/v1/search?q=theirs", headers=auth(t)).get_json()
    assert r["results"] == []
    assert len(client.get("/api/v1/search?q=mine", headers=auth(t)).get_json()["results"]) == 1


def test_other_account_isolated(client, msgs, device, repos, services):
    msgs.ingest(device, [item("a")])
    bob = repos.accounts.create("bob", status="active", now=1)
    t = services.tokens.issue_token(bob.id, {"read"}, None, "r")
    assert client.get("/api/v1/messages", headers=auth(t)).get_json()["messages"] == []
    assert client.get("/api/v1/conversations", headers=auth(t)).get_json()["conversations"] == []


def test_conversations_distinct_most_recent_first(client, msgs, device, token):
    msgs.ingest(device, [item("a", address="0412345678", ts=100), item("b", address="0499999999", ts=300),
                         item("c", address="0412345678", ts=200), item("d", address="TELSTRA", ts=50)])
    j = client.get("/api/v1/conversations", headers=auth(token)).get_json()
    assert [c.pop("unread") for c in j["conversations"]] == [1, 2, 1]       # Task 56: every inbound message is unread
    assert j["conversations"] == [
        {"address": "+61499999999", "last_ts_ms": 300, "count": 1},
        {"address": "+61412345678", "last_ts_ms": 200, "count": 2},
        {"address": "TELSTRA", "last_ts_ms": 50, "count": 1}]


def test_search_window_90_days(client, msgs, device, token, clock):
    clock.t = 200 * 86400.0
    now_ms = int(clock.t * 1000)
    msgs.ingest(device, [item("new", body="Needle in new", ts=now_ms - 89 * DAY_MS),
                         item("old", body="needle in old", ts=now_ms - 91 * DAY_MS),
                         item("addr", body="x", address="0412999888", ts=now_ms - DAY_MS)])
    j = client.get("/api/v1/search?q=NEEDLE", headers=auth(token)).get_json()
    assert [m["body"] for m in j["results"]] == ["Needle in new"]
    assert j["window_days"] == 90 and j["truncated"] is False
    j = client.get("/api/v1/search?q=999888", headers=auth(token)).get_json()
    assert len(j["results"]) == 1
    assert client.get("/api/v1/search", headers=auth(token)).status_code == 400


def test_search_max_100_results_truncated(client, msgs, device, token, clock):
    now_ms = int(clock.t * 1000)
    msgs.ingest(device, [item(f"m{i}", body="hit", ts=now_ms - i) for i in range(60)])
    msgs.ingest(device, [item(f"n{i}", body="hit", ts=now_ms - 100 - i) for i in range(41)])
    j = client.get("/api/v1/search?q=hit", headers=auth(token)).get_json()
    assert len(j["results"]) == 100 and j["truncated"] is True


def test_resync_rings_sync_doorbell(client, token, bell, device):
    r = client.post(f"/api/v1/devices/{device.id}/resync", headers=auth(token))
    assert r.status_code == 202
    [(did, typ, pid)] = bell.rings
    assert (did, typ) == (device.id, "sync") and pid.startswith("sync-") and len(pid) > 10


def test_resync_503_not_configured_and_owner_only(client, token, bell, device, repos, services):
    bell.is_configured = False
    assert client.post(f"/api/v1/devices/{device.id}/resync", headers=auth(token)).status_code == 503
    bell.is_configured = True
    bob = repos.accounts.create("bob", status="active", now=1)
    bt = services.tokens.issue_token(bob.id, {"send"}, None, "b")
    assert client.post(f"/api/v1/devices/{device.id}/resync", headers=auth(bt)).status_code == 404
    assert client.post("/api/v1/devices/nope/resync", headers=auth(token)).status_code == 404
    ro = services.tokens.issue_token(device.account_id, {"read"}, None, "ro")
    assert client.post(f"/api/v1/devices/{device.id}/resync", headers=auth(ro)).status_code == 403
    assert bell.rings == []


def test_resync_session_requires_csrf(client, services, account, device, bell):
    with client.session_transaction() as sess:
        sess["account_id"] = account.id
        sess["csrf"] = "tok"
    url = f"/api/v1/devices/{device.id}/resync"
    assert client.post(url).status_code == 403
    assert client.post(url, headers={"X-CSRF-Token": "tok"}).status_code == 202


def test_sync_cursor(client, dsign, msgs, device):
    path = "/api/v1/device/sync-cursor"
    assert client.get(path, headers=dsign(path, method="GET")).get_json() == {"max_ts_ms": None}
    msgs.ingest(device, [item("a", ts=10), item("b", ts=99), item("c", ts=50)])
    assert client.get(path, headers=dsign(path, method="GET")).get_json() == {"max_ts_ms": 99}
    assert client.get(path).status_code == 401


def test_logs_never_include_body_or_full_number(client, dsign, caplog):
    caplog.set_level(logging.DEBUG)
    assert post(client, dsign, [raw("a", body="SECRETBODYTEXT"), raw("a", body="SECRETBODYTEXT")]).status_code == 200
    post(client, dsign, [raw("bad", body="SECRETBODYTEXT", direction="x")])
    text = caplog.text
    assert "SECRETBODYTEXT" not in text and "0412345678" not in text and "61412345678" not in text
