"""Task 53: texts SENT through the gateway (jobs) appear in conversations and threads; the phone's re-upload of
its SENT box is matched one-to-one against jobs (ingest-time skip + read-time guard)."""
import json

import pytest

from smsgw.db.repos import Device
from smsgw.messages import InboundItem

from .conftest import auth

NOW_MS = 1_000_000_000          # == clock.t (1_000_000 s) * 1000


def item(mid, direction="out", address="0412345678", body="hello", ts=NOW_MS, sim=5):
    return InboundItem(mid, direction, address, body, sim, ts)


def thread(client, token, conv="0412345678", **q):
    qs = "&".join(f"{k}={v}" for k, v in {"conversation": conv, **q}.items())
    r = client.get(f"/api/v1/messages?{qs}", headers=auth(token))
    assert r.status_code == 200
    return r.get_json()


def convs(client, token, unread=False):
    """The conversation list without the Task 56 `unread` counts (tests/live/test_conversation_menu.py covers those)."""
    j = client.get("/api/v1/conversations", headers=auth(token)).get_json()
    if not unread:
        for c in j["conversations"]:
            c.pop("unread", None)
    return j


def send(jobs, account, device, text="hello", to="0412345678", at=None):
    if at is not None:
        jobs._now.t = at
    return jobs.enqueue(account, to, text, device.id)[0]


# ---- thread ----
def test_thread_includes_job_as_outbound_entry(client, jobs, account, device, token):
    j = send(jobs, account, device, "hi there")
    m = thread(client, token)["messages"]
    assert len(m) == 1
    e = m[0]
    assert e["direction"] == "out" and e["job_id"] == j.id and e["id"] == j.id
    assert e["body"] == "hi there" and e["address"] == "+61412345678"
    assert e["state"] == "queued" and e["device_id"] == device.id
    assert e["ts_ms"] == j.created_ts * 1000 and e["failure_reason"] is None
    assert (e["segments_total"], e["segments_sent"], e["segments_delivered"], e["segments_failed"]) == (0, 0, 0, 0)


def test_job_entry_reflects_state_segments_and_failure(client, jobs, account, device, token, repos):
    a = send(jobs, account, device, "a")
    b = send(jobs, account, device, "b")
    repos.jobs.set_state(a.id, "delivered", 5)
    repos.jobs.update_segments(a.id, 5, total=2, sent=2, delivered=2, failed=0)
    repos.jobs.set_state(b.id, "failed", 5, failure_reason="no_service")
    by = {e["job_id"]: e for e in thread(client, token)["messages"]}
    assert by[a.id]["state"] == "delivered" and by[a.id]["segments_delivered"] == 2 and by[a.id]["segments_total"] == 2
    assert by[b.id]["state"] == "failed" and by[b.id]["failure_reason"] == "no_service"


def test_thread_merges_inbound_and_jobs_in_ts_order(client, jobs, msgs, account, device, token, clock):
    msgs.ingest(device, [item("i1", "in", ts=NOW_MS - 5000, body="first")])
    send(jobs, account, device, "second")
    msgs.ingest(device, [item("i2", "in", ts=NOW_MS + 5000, body="third")])
    assert [e["body"] for e in thread(client, token)["messages"]] == ["first", "second", "third"]


def test_same_number_in_two_forms_is_one_conversation(client, jobs, msgs, account, device, token):
    msgs.ingest(device, [item("i1", "in", address="+61412345678", body="in", ts=NOW_MS - 1000)])
    send(jobs, account, device, "out", to="0412 345 678")
    for form in ("0412345678", "+61412345678", "0412%20345%20678"):
        assert [e["body"] for e in thread(client, token, form)["messages"]] == ["in", "out"]
    c = convs(client, token)["conversations"]
    assert c == [{"address": "+61412345678", "last_ts_ms": NOW_MS, "count": 2}]


def test_thread_without_conversation_filter_lists_jobs_too(client, jobs, account, device, token):
    send(jobs, account, device, "a", to="0412345678")
    send(jobs, account, device, "b", to="0499999999")
    assert sorted(e["body"] for e in thread(client, token, conv="")["messages"]) == ["a", "b"]


# ---- conversations list ----
def test_conversations_include_send_only_numbers(client, jobs, msgs, account, device, token, clock):
    send(jobs, account, device, "x", to="0499999999", at=1_000_100)
    msgs.ingest(device, [item("i1", "in", address="0412345678", ts=NOW_MS)])
    c = convs(client, token)
    assert c["conversations"] == [
        {"address": "+61499999999", "last_ts_ms": 1_000_100_000, "count": 1},
        {"address": "+61412345678", "last_ts_ms": NOW_MS, "count": 1}]
    assert c["truncated"] is False


def test_conversation_last_ts_is_max_over_both_and_count_sums(client, jobs, msgs, account, device, token, clock):
    msgs.ingest(device, [item("i1", "in", ts=NOW_MS + 500_000), item("i2", "in", ts=NOW_MS - 5)])
    send(jobs, account, device, "x")
    send(jobs, account, device, "y", at=1_000_900)
    assert convs(client, token)["conversations"] == [
        {"address": "+61412345678", "last_ts_ms": 1_000_900_000, "count": 4}]


def test_conversations_truncation_over_merged_sources(client, jobs, msgs, account, device, token, monkeypatch):
    import smsgw.messages as m
    monkeypatch.setattr(m, "CONVERSATIONS_LIMIT", 2)
    msgs.ingest(device, [item("a", "in", address="0411111111", ts=10), item("b", "in", address="0422222222", ts=20)])
    send(jobs, account, device, "x", to="0433333333")          # newest
    send(jobs, account, device, "y", to="0411111111")          # makes 0411 newest-but-one
    j = convs(client, token)
    assert [c["address"] for c in j["conversations"]] == ["+61433333333", "+61411111111"] or \
           [c["address"] for c in j["conversations"]] == ["+61411111111", "+61433333333"]
    assert j["truncated"] is True and len(j["conversations"]) == 2


# ---- scoping ----
def test_device_restricted_token_sees_only_its_jobs(client, jobs, account, device, repos, services, token):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="B", status="active", created_ts=1))
    jobs.enqueue(account, "0412345678", "mine", device.id)
    jobs.enqueue(account, "0499999999", "theirs", "dev2")
    t = services.tokens.issue_token(account.id, {"read"}, "dev1", "r")
    assert [e["body"] for e in thread(client, t, conv="")["messages"]] == ["mine"]
    assert [c["address"] for c in convs(client, t)["conversations"]] == ["+61412345678"]
    assert len(convs(client, token)["conversations"]) == 2
    assert client.get("/api/v1/messages?device_id=dev2", headers=auth(t)).status_code == 403


def test_other_accounts_jobs_not_visible(client, jobs, account, device, repos, services):
    send(jobs, account, device, "secret")
    bob = repos.accounts.create("bob", status="active", now=1)
    t = services.tokens.issue_token(bob.id, {"read"}, None, "r")
    assert thread(client, t)["messages"] == []
    assert convs(client, t)["conversations"] == []


def test_admin_still_403(client, repos, services):
    adm = repos.accounts.create("sysadmin", role="admin", status="active", now=1)
    t = services.tokens.issue_token(adm.id, {"read"}, None, "r")
    assert client.get("/api/v1/conversations", headers=auth(t)).status_code == 403
    assert client.get("/api/v1/messages", headers=auth(t)).status_code == 403


# ---- cursor paging across the merged stream ----
def test_cursor_paging_across_merged_stream(client, jobs, msgs, account, device, token, clock):
    msgs.ingest(device, [item(f"i{n}", "in", ts=NOW_MS + n * 1000, body=f"in{n}") for n in (0, 2, 4, 6)])
    for n in (1, 3, 5):
        send(jobs, account, device, f"out{n}", at=1_000_000 + n)
    # two entries with the identical ts_ms across the two sources
    msgs.ingest(device, [item("tie", "in", ts=(1_000_000 + 3) * 1000, body="tie")])
    want = [e["body"] for e in thread(client, token, limit=200)["messages"]]
    assert len(want) == 8 and want[:3] == ["in0", "out1", "in2"]
    got, cur = [], None
    for _ in range(20):
        r = thread(client, token, limit=3, **({"after": cur} if cur else {}))
        got += [e["body"] for e in r["messages"]]
        cur = r["next_cursor"]
        if not cur:
            break
    assert got == want


def test_cursor_after_job_with_ms_ts_between_seconds(client, jobs, msgs, account, device, token, clock):
    msgs.ingest(device, [item("a", "in", ts=NOW_MS - 1, body="a"), item("b", "in", ts=NOW_MS + 1, body="b")])
    send(jobs, account, device, "j")
    r = thread(client, token, limit=1)
    assert [e["body"] for e in r["messages"]] == ["a"]
    r = thread(client, token, limit=1, after=r["next_cursor"])
    assert [e["body"] for e in r["messages"]] == ["j"]
    r = thread(client, token, limit=1, after=r["next_cursor"])
    assert [e["body"] for e in r["messages"]] == ["b"] and r["next_cursor"] is None


# ---- Task 54: order=desc (newest N, then walk back) ----
def test_order_desc_is_the_exact_reverse_and_pages_back(client, jobs, msgs, account, device, token, clock):
    msgs.ingest(device, [item(f"i{n}", "in", ts=NOW_MS + n * 1000, body=f"in{n}") for n in (0, 2, 4, 6)])
    for n in (1, 3, 5):
        send(jobs, account, device, f"out{n}", at=1_000_000 + n)
    msgs.ingest(device, [item("tie", "in", ts=(1_000_000 + 3) * 1000, body="tie")])
    msgs.ingest(device, [item("frac", "in", ts=NOW_MS + 4500, body="frac")])        # ms between two job seconds
    want = [e["body"] for e in thread(client, token, limit=200)["messages"]]
    assert [e["body"] for e in thread(client, token, limit=200, order="desc")["messages"]] == want[::-1]
    r = thread(client, token, limit=3, order="desc")
    assert [e["body"] for e in r["messages"]] == want[::-1][:3]        # the newest page in one call, newest first
    got, cur = [], None
    for _ in range(20):
        r = thread(client, token, limit=2, order="desc", **({"after": cur} if cur else {}))
        got += [e["body"] for e in r["messages"]]
        cur = r["next_cursor"]
        if not cur:
            break
    assert got == want[::-1]


def test_order_desc_cursor_after_job_with_ms_ts_between_seconds(client, jobs, msgs, account, device, token, clock):
    msgs.ingest(device, [item("a", "in", ts=NOW_MS - 1, body="a"), item("b", "in", ts=NOW_MS + 1, body="b")])
    send(jobs, account, device, "j")
    r = thread(client, token, limit=1, order="desc")
    assert [e["body"] for e in r["messages"]] == ["b"]
    r = thread(client, token, limit=1, order="desc", after=r["next_cursor"])
    assert [e["body"] for e in r["messages"]] == ["j"]
    r = thread(client, token, limit=1, order="desc", after=r["next_cursor"])
    assert [e["body"] for e in r["messages"]] == ["a"] and r["next_cursor"] is None


def test_order_must_be_asc_or_desc(client, token):
    r = client.get("/api/v1/messages?order=sideways", headers=auth(token))
    assert r.status_code == 400 and r.get_json()["error"] == "bad_order"
    assert client.get("/api/v1/messages?order=asc", headers=auth(token)).status_code == 200


# ---- dedupe: ingest time ----
def test_ingest_skips_out_message_matching_a_job(client, jobs, msgs, account, device, token, repos):
    j = send(jobs, account, device, "hello")
    res = msgs.ingest(device, [item("o1", "out", body="hello", ts=NOW_MS + 30_000)])
    assert (res.stored, res.matched) == (0, 1)
    assert repos.messages.get_by_device_msg(device.id, "o1") is None
    assert repos.jobs.get(j.id).matched_device_msg_id == "o1"
    assert [e["job_id"] for e in thread(client, token)["messages"]] == [j.id]


def test_ingest_reupload_of_matched_message_is_idempotent(msgs, jobs, account, device, repos):
    send(jobs, account, device, "hello")
    msgs.ingest(device, [item("o1", body="hello")])
    r = msgs.ingest(device, [item("o1", body="hello")])
    assert (r.stored, r.matched, r.duplicates) == (0, 1, 0)
    assert repos.messages.get_by_device_msg(device.id, "o1") is None


def test_ingest_is_one_to_one(msgs, jobs, account, device, repos):
    send(jobs, account, device, "same")
    r = msgs.ingest(device, [item("o1", body="same"), item("o2", body="same", ts=NOW_MS + 1000)])
    assert (r.stored, r.matched) == (1, 1)
    assert repos.messages.get_by_device_msg(device.id, "o2") is not None


def test_ingest_two_jobs_two_messages_all_matched(msgs, jobs, account, device):
    send(jobs, account, device, "same")
    send(jobs, account, device, "same")
    r = msgs.ingest(device, [item("o1", body="same"), item("o2", body="same")])
    assert (r.stored, r.matched) == (0, 2)


@pytest.mark.parametrize("kw", [
    {"body": "different"},                          # body differs
    {"ts": NOW_MS + 601_000},                       # outside the 10 minute window
    {"ts": NOW_MS - 601_000},
    {"address": "0499999999"},                      # other number
    {"direction": "in"},                            # not an outbound upload
])
def test_ingest_non_matching_is_stored(msgs, jobs, account, device, repos, kw):
    send(jobs, account, device, "hello")
    r = msgs.ingest(device, [item("o1", **{"body": "hello", **kw})])
    assert (r.stored, r.matched) == (1, 0)


def test_ingest_other_device_does_not_match(msgs, jobs, account, device, repos):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="B", status="active", created_ts=1))
    send(jobs, account, device, "hello")
    r = msgs.ingest(repos.devices.get("dev2"), [item("o1", body="hello")])
    assert (r.stored, r.matched) == (1, 0)


def test_window_edge_exactly_ten_minutes_matches(msgs, jobs, account, device):
    send(jobs, account, device, "hello")
    assert msgs.ingest(device, [item("o1", body="hello", ts=NOW_MS + 600_000)]).matched == 1


def test_device_endpoint_reports_matched(client, dsign, jobs, account, device):
    send(jobs, account, device, "hello")
    body = json.dumps({"messages": [{"device_msg_id": "o1", "direction": "out", "address": "0412345678",
                                     "body": "hello", "sim_subscription_id": 5, "ts_ms": NOW_MS}]}).encode()
    r = client.post("/api/v1/device/messages", data=body, headers=dsign("/api/v1/device/messages", body))
    j = r.get_json()
    assert (j["stored"], j["duplicates"], j["matched"], j["acked"]) == (0, 0, 1, ["o1"])


# ---- dedupe: read-time guard for rows stored before ----
def legacy_out(repos, msgs, device, mid, body="hello", ts=NOW_MS, address="0412345678"):
    """An out message stored the way rows were before ingest matching existed."""
    from smsgw.db.repos import Message  # noqa: F401
    mid_row = "legacy" + mid
    aad = mid_row.encode()
    c = msgs._crypto
    repos.messages.insert_if_new(device.id, mid, account_id=device.account_id, direction="out",
                                 address_enc=c.encrypt(b"+61412345678", aad),
                                 address_blind=msgs._blind(device.account_id, "+61412345678"),
                                 body_enc=c.encrypt(body.encode(), aad), ts_ms=ts, sim_subscription_id=5,
                                 message_id=mid_row)


def test_read_guard_hides_legacy_duplicate_and_shows_job(client, jobs, msgs, account, device, token, repos):
    j = send(jobs, account, device, "hello")
    legacy_out(repos, msgs, device, "o1", ts=NOW_MS + 20_000)
    t = thread(client, token)["messages"]
    assert [e.get("job_id") for e in t] == [j.id]
    assert convs(client, token)["conversations"] == [{"address": "+61412345678", "last_ts_ms": NOW_MS, "count": 1}]


def test_read_guard_two_jobs_one_message_hides_only_one(client, jobs, msgs, account, device, token, repos):
    a = send(jobs, account, device, "same")
    b = send(jobs, account, device, "same")
    legacy_out(repos, msgs, device, "o1", body="same")
    t = thread(client, token)["messages"]
    assert sorted(e["job_id"] for e in t) == sorted([a.id, b.id])
    assert len(t) == 2


def test_read_guard_one_job_two_messages_hides_only_one(client, jobs, msgs, account, device, token, repos):
    send(jobs, account, device, "same")
    legacy_out(repos, msgs, device, "o1", body="same")
    legacy_out(repos, msgs, device, "o2", body="same", ts=NOW_MS + 1000)
    t = thread(client, token)["messages"]
    assert len(t) == 2 and sum(1 for e in t if e.get("job_id")) == 1
    assert convs(client, token)["conversations"][0]["count"] == 2


def test_read_guard_non_matching_not_hidden(client, jobs, msgs, account, device, token, repos):
    send(jobs, account, device, "hello")
    legacy_out(repos, msgs, device, "o1", body="other")
    legacy_out(repos, msgs, device, "o2", ts=NOW_MS + 700_000)
    assert len(thread(client, token)["messages"]) == 3


def test_read_guard_paging_stays_correct_with_hidden_rows(client, jobs, msgs, account, device, token, repos, clock):
    for n in range(4):
        send(jobs, account, device, f"t{n}", at=1_000_000 + n * 10)
        legacy_out(repos, msgs, device, f"o{n}", body=f"t{n}", ts=(1_000_000 + n * 10) * 1000 + 5)
    got, cur = [], None
    for _ in range(10):
        r = thread(client, token, limit=3, **({"after": cur} if cur else {}))
        got += [e["body"] for e in r["messages"]]
        cur = r["next_cursor"]
        if not cur:
            break
    assert got == ["t0", "t1", "t2", "t3"]


def test_read_guard_last_ts_ignores_hidden_message(client, jobs, msgs, account, device, token, repos):
    send(jobs, account, device, "hello")
    legacy_out(repos, msgs, device, "o1", ts=NOW_MS + 500_000)
    assert convs(client, token)["conversations"][0]["last_ts_ms"] == NOW_MS


def test_matched_job_not_reused_by_read_guard(client, jobs, msgs, account, device, token, repos):
    send(jobs, account, device, "hello")
    msgs.ingest(device, [item("o1", body="hello")])          # consumes the job at ingest
    legacy_out(repos, msgs, device, "o2", ts=NOW_MS + 1000)   # a genuinely separate phone-typed copy
    assert len(thread(client, token)["messages"]) == 2
