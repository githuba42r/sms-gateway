"""Task 56: read state, stars, bulk delete (all / older than N days), dry run, tombstones, retention, events."""
import pytest

from .conftest import Sse  # noqa: F401

NOW = (1_000_000 + 400 * 86400) * 1000          # the test clock is moved 400 days on: room for the 365-day preset
DAY = 86_400_000
ADDR = "+61412345678"
PRESETS = [7, 30, 90, 180, 365]


@pytest.fixture
def lw(lw):
    lw.clock.t = NOW / 1000
    return lw


def up(lw, *items, addr=ADDR):
    """items: (device_msg_id, direction, body, age_days)"""
    r = lw.dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": i[0], "direction": i[1], "address": addr, "body": i[2], "sim_subscription_id": 1,
         "ts_ms": NOW - int(i[3] * DAY)} for i in items]})
    assert r.status_code == 200, r.json


def mid(lw, dmid):
    return lw.ns.repos.messages.get_by_device_msg(lw.dev.device_id, dmid).id


def thread(lw, client=None):
    return (client or lw.client).get("/api/v1/messages?conversation=0412345678").json["messages"]


def convs(lw):
    return lw.client.get("/api/v1/conversations").json["conversations"]


def post(lw, path, body, client=None, headers=None):
    return (client or lw.client).post(path, json=body, headers=lw.csrf if headers is None else headers)


def cdel(lw, scope="all", days=None, dry=False, confirm=True, **kw):
    b = {"address": ADDR, "scope": scope, "dry_run": dry}
    if days is not None:
        b["days"] = days
    if confirm:
        b["confirm"] = "delete"
    b.update(kw)
    return post(lw, "/api/v1/conversations/delete", b)


def star(lw, eid, on=True, client=None, headers=None):
    c = client or lw.client
    return (c.put if on else c.delete)(f"/api/v1/messages/{eid}/star", headers=lw.csrf if headers is None else headers)


def job(lw, text="sent text", state="sent"):
    r = lw.client.post("/api/v1/messages", headers=lw.csrf, json={"to": "0412345678", "text": text,
                                                                     "device_id": lw.dev.device_id})
    assert r.status_code == 202, r.json
    j = r.json["jobs"][0]["id"]
    if state != "queued":
        lw.ns.repos.jobs.set_state(j, state, 5)
    return j


# ---- read state ----
def test_unread_counts_inbound_after_marker_only(lw):
    up(lw, ("a", "in", "x", 1), ("b", "in", "y", 2), ("c", "out", "z", 0.5))
    assert convs(lw)[0]["unread"] == 2                                  # outbound never counts
    r = post(lw, "/api/v1/conversations/read", {"address": "0412345678"})
    assert r.status_code == 200 and r.json == {"ok": True, "unread": 0}
    assert convs(lw)[0]["unread"] == 0
    up(lw, ("d", "in", "new", 0))                                       # not older than the marker? marker == now: ts == now is read
    assert convs(lw)[0]["unread"] == 0


def test_new_message_after_marker_is_unread(lw, monkeypatch):
    up(lw, ("a", "in", "x", 1))
    post(lw, "/api/v1/conversations/read", {"address": ADDR})
    # a message arriving later than the marker: marker was NOW; ts NOW+1 is newer
    r = lw.dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": "late", "direction": "in", "address": ADDR, "body": "hi", "sim_subscription_id": 1, "ts_ms": NOW + 5000}]})
    assert r.status_code == 200
    assert convs(lw)[0]["unread"] == 1


def test_marker_never_moves_back_and_covers_future_dated_messages(lw):
    up(lw, ("f", "in", "future", -2))                                   # 2 days in the future (phone clock ahead)
    post(lw, "/api/v1/conversations/read", {"address": ADDR})
    assert convs(lw)[0]["unread"] == 0


def test_history_older_than_30_days_is_never_unread(lw):
    up(lw, ("old", "in", "ancient", 45), ("new", "in", "recent", 3))
    assert convs(lw)[0]["unread"] == 1


def test_read_forms_of_the_number_are_one_conversation(lw):
    up(lw, ("a", "in", "x", 1))
    assert post(lw, "/api/v1/conversations/read", {"address": "0412 345 678"}).status_code == 200
    assert convs(lw)[0]["unread"] == 0


@pytest.mark.parametrize("body", [{}, {"address": ""}, {"address": 5}, None])
def test_read_bad_address(lw, body):
    assert post(lw, "/api/v1/conversations/read", body).status_code == 400


def test_read_is_per_account(lw):
    up(lw, ("a", "in", "x", 1))
    bob, bcsrf, _ = lw.other_user("bob")
    assert post(lw, "/api/v1/conversations/read", {"address": ADDR}, client=bob, headers=bcsrf).status_code == 200
    assert convs(lw)[0]["unread"] == 1                                  # bob's marker is not alice's


def test_read_event_only_when_something_was_unread(lw):
    up(lw, ("a", "in", "x", 1))
    s = lw.stream()
    post(lw, "/api/v1/conversations/read", {"address": ADDR})
    ev = s.wait_event("conversation.updated")
    assert ev["data"] == {"reason": "read"}
    post(lw, "/api/v1/conversations/read", {"address": ADDR})
    s.drain()
    assert len(s.events("conversation.updated")) == 1
    assert "412345678" not in s.raw
    s.close()


# ---- stars ----
def test_star_unstar_idempotent_and_listed(lw):
    up(lw, ("a", "in", "x", 1), ("b", "in", "y", 2))
    a = mid(lw, "a")
    assert star(lw, a).json == {"ok": True, "starred": True} and star(lw, a).status_code == 200
    assert {m["id"]: m["starred"] for m in thread(lw)}[a] is True
    assert [m["starred"] for m in thread(lw)].count(True) == 1
    r = lw.client.get("/api/v1/search?q=x").json["results"]
    assert r[0]["starred"] is True
    assert star(lw, a, False).json == {"ok": True, "starred": False} and star(lw, a, False).status_code == 200
    assert not any(m["starred"] for m in thread(lw))


def test_star_a_job(lw):
    j = job(lw)
    assert star(lw, j).status_code == 200
    assert thread(lw)[0]["starred"] is True


def test_star_csrf_token_and_unknown(lw):
    up(lw, ("a", "in", "x", 1))
    a = mid(lw, "a")
    assert lw.client.put(f"/api/v1/messages/{a}/star").status_code == 403
    assert lw.client.delete(f"/api/v1/messages/{a}/star").status_code == 403
    tok = lw.token(["read", "send"])
    for m in ("put", "delete"):
        r = getattr(lw.app.test_client(), m)(f"/api/v1/messages/{a}/star", headers=tok)
        assert r.status_code in (401, 403)
    assert star(lw, "0" * 32).status_code == 404
    assert not any(m["starred"] for m in thread(lw))


def test_star_other_account_404(lw):
    up(lw, ("a", "in", "x", 1))
    j = job(lw)
    bob, bcsrf, _ = lw.other_user("bob")
    for eid in (mid(lw, "a"), j):
        assert star(lw, eid, client=bob, headers=bcsrf).status_code == 404
    assert not any(m["starred"] for m in thread(lw))


def test_star_event_and_audit_have_no_content(lw):
    up(lw, ("a", "in", "SECRET-BODY", 1))
    s = lw.stream()
    a = mid(lw, "a")
    star(lw, a)
    assert s.wait_event("conversation.updated")["data"] == {"reason": "starred", "id": a, "starred": True}
    assert "SECRET" not in s.raw and "412345678" not in s.raw
    s.close()
    ents = [e for e in lw.ns.services.audit.list(limit=50) if e["action"] == "message.star"]
    assert len(ents) == 1 and "SECRET" not in str(ents) and "412345678" not in str(ents)


def test_single_delete_of_a_starred_message_works_and_drops_the_star(lw):
    up(lw, ("a", "in", "x", 1))
    a = mid(lw, "a")
    star(lw, a)
    assert lw.client.delete(f"/api/v1/messages/{a}", json={"confirm": "delete"}, headers=lw.csrf).status_code == 200
    assert lw.ns.repos.messages.starred_ids(lw.acct.id) == set()


# ---- bulk delete ----
def test_delete_all_keeps_starred_and_active_jobs(lw):
    up(lw, ("a", "in", "x", 1), ("b", "in", "y", 2), ("c", "out", "z", 3))
    j_sent = job(lw, "done", "sent")
    j_q = job(lw, "waiting", "queued")
    j_l = job(lw, "leased", "leased")
    star(lw, mid(lw, "b"))
    star(lw, j_sent)
    r = cdel(lw)
    assert r.status_code == 200 and r.json == {"ok": True, "dry_run": False, "deleted": 2, "kept_starred": 2, "skipped_active": 2}
    assert sorted(m["id"] for m in thread(lw)) == sorted([mid(lw, "b"), j_sent, j_q, j_l])
    assert lw.ns.repos.jobs.get(j_q) is not None and lw.ns.repos.jobs.get(j_l) is not None


@pytest.mark.parametrize("scope,days", [("all", None)] + [("older_than_days", d) for d in PRESETS])
def test_dry_run_changes_nothing_and_equals_the_real_counts(lw, scope, days):
    up(lw, ("a", "in", "x", 1), ("b", "in", "y", 40), ("c", "out", "z", 100), ("d", "in", "w", 400),
       ("e", "in", "v", 200), ("f", "in", "u", 8))
    job(lw, "done", "sent")
    job(lw, "waiting", "queued")
    star(lw, mid(lw, "b"))
    star(lw, mid(lw, "d"))
    before = thread(lw)
    dry = cdel(lw, scope, days, dry=True, confirm=False)
    assert dry.status_code == 200 and dry.json["dry_run"] is True
    assert thread(lw) == before and len(_rows(lw, "message_tombstones")) == 0
    real = cdel(lw, scope, days)
    for k in ("deleted", "kept_starred", "skipped_active"):
        assert real.json[k] == dry.json[k], k
    assert len(before) - len(thread(lw)) == real.json["deleted"]
    assert len(_rows(lw, "message_tombstones")) == real.json["deleted"]
    # starred ones survive every preset
    assert {mid(lw, "b"), mid(lw, "d")} <= {m["id"] for m in thread(lw)}


@pytest.mark.parametrize("days", PRESETS)
def test_older_than_each_preset(lw, days):
    ages = [days - 1, days + 1, days + 10]
    up(lw, *[(f"m{i}", "in", f"b{i}", a) for i, a in enumerate(ages)])
    star(lw, mid(lw, "m2"))
    dry = cdel(lw, "older_than_days", days, dry=True, confirm=False).json
    assert (dry["deleted"], dry["kept_starred"]) == (1, 1)
    real = cdel(lw, "older_than_days", days).json
    assert (real["deleted"], real["kept_starred"]) == (1, 1)
    assert sorted(m["body"] for m in thread(lw)) == ["b0", "b2"]
    assert lw.ns.repos.messages.is_tombstoned(lw.dev.device_id, "m1")
    assert not lw.ns.repos.messages.is_tombstoned(lw.dev.device_id, "m0")


def test_older_than_covers_jobs_by_their_time(lw):
    j = job(lw, "recent", "sent")                                       # created at the test clock: age 0
    old = job(lw, "stale", "sent")
    from sqlalchemy import update
    from smsgw.db import schema as s
    with lw.ns.repos.jobs.engine.begin() as c:
        c.execute(update(s.jobs).where(s.jobs.c.id == old).values(created_ts=NOW // 1000 - 40 * 86400))
    r = cdel(lw, "older_than_days", 30).json
    assert r["deleted"] == 1 and [m["id"] for m in thread(lw)] == [j]


@pytest.mark.parametrize("days", [0, 1, 8, 31, 366, -7, "7", 7.5, True, None])
def test_bad_days_is_422(lw, days):
    up(lw, ("a", "in", "x", 400))
    for dry in (True, False):
        b = {"address": ADDR, "scope": "older_than_days", "days": days, "dry_run": dry, "confirm": "delete"}
        r = post(lw, "/api/v1/conversations/delete", b)
        assert r.status_code == 422 and r.json["error"] == "bad_days"
    assert len(thread(lw)) == 1


def test_bad_scope_and_confirm_and_bad_dry_run(lw):
    up(lw, ("a", "in", "x", 1))
    assert post(lw, "/api/v1/conversations/delete", {"address": ADDR, "scope": "x", "confirm": "delete"}).json["error"] == "bad_scope"
    for c in (None, "yes", True):
        b = {"address": ADDR, "scope": "all"}
        if c is not None:
            b["confirm"] = c
        r = post(lw, "/api/v1/conversations/delete", b)
        assert r.status_code == 422 and r.json["error"] == "confirmation_required"
    assert post(lw, "/api/v1/conversations/delete", {"address": ADDR, "scope": "all", "dry_run": "yes", "confirm": "delete"}).status_code == 422
    assert post(lw, "/api/v1/conversations/delete", {"scope": "all", "confirm": "delete"}).status_code == 400
    assert len(thread(lw)) == 1


def test_delete_csrf_and_token(lw):
    up(lw, ("a", "in", "x", 1))
    body = {"address": ADDR, "scope": "all", "confirm": "delete"}
    assert lw.client.post("/api/v1/conversations/delete", json=body).status_code == 403
    assert lw.client.post("/api/v1/conversations/read", json={"address": ADDR}).status_code == 403
    tok = lw.token(["read", "send"])
    for p, b in (("/api/v1/conversations/delete", body), ("/api/v1/conversations/read", {"address": ADDR})):
        r = lw.app.test_client().post(p, json=b, headers=tok)
        assert r.status_code in (401, 403)
    assert len(thread(lw)) == 1


def test_delete_idor_other_accounts_conversation_untouched(lw):
    up(lw, ("a", "in", "x", 1))
    bob, bcsrf, _ = lw.other_user("bob")
    r = post(lw, "/api/v1/conversations/delete", {"address": ADDR, "scope": "all", "confirm": "delete"}, client=bob, headers=bcsrf)
    assert r.status_code == 200 and r.json["deleted"] == 0              # bob has no such conversation
    assert len(thread(lw)) == 1 and not lw.ns.repos.messages.is_tombstoned(lw.dev.device_id, "a")


def test_bulk_delete_leaves_tombstones_and_reupload_is_ignored(lw):
    up(lw, ("a", "in", "x", 1), ("b", "out", "y", 2))
    cdel(lw)
    assert thread(lw) == []
    up(lw, ("a", "in", "x", 1), ("b", "out", "y", 2), ("c", "in", "fresh", 0))
    assert [m["body"] for m in thread(lw)] == ["fresh"]


def test_bulk_delete_job_with_matched_upload_and_pending_upload(lw):
    j1 = job(lw, "one", "sent")
    up(lw, ("o1", "out", "one", 0))                                     # matched to j1
    j2 = job(lw, "two", "failed")
    cdel(lw)
    assert thread(lw) == []
    up(lw, ("o1", "out", "one", 0), ("o2", "out", "two", 0))
    assert thread(lw) == []
    assert lw.ns.repos.jobs.get(j1) is None and lw.ns.repos.jobs.get(j2) is None


def test_bulk_delete_removes_hidden_duplicate_with_its_job(lw):
    up(lw, ("o1", "out", "dup text", 0))
    j = job(lw, "dup text", "sent")
    assert [m["id"] for m in thread(lw)] == [j]
    assert cdel(lw, dry=True, confirm=False).json["deleted"] == 1       # the duplicate is not an entry of its own
    assert cdel(lw).json["deleted"] == 1
    assert lw.ns.repos.messages.get_by_device_msg(lw.dev.device_id, "o1") is None
    up(lw, ("o1", "out", "dup text", 0))
    assert thread(lw) == []


def test_conversation_drops_out_of_the_list_and_other_conversations_stay(lw):
    up(lw, ("a", "in", "x", 1))
    up(lw, ("z", "in", "other", 1), addr="+61433333333")
    cdel(lw)
    assert [c["address"] for c in convs(lw)] == ["+61433333333"]


def test_bulk_delete_audit_and_event_have_no_content(lw):
    up(lw, ("a", "in", "SECRET-BODY", 1))
    s = lw.stream()
    cdel(lw)
    assert s.wait_event("conversation.updated")["data"] == {"reason": "deleted"}
    assert "SECRET" not in s.raw and "412345678" not in s.raw
    s.close()
    ents = [e for e in lw.ns.services.audit.list(limit=50) if e["action"] == "conversation.delete"]
    assert len(ents) == 1 and "SECRET" not in str(ents) and "412345678" not in str(ents)
    assert "deleted=1" in ents[0]["detail"]
    # a dry run leaves no audit entry or event
    up(lw, ("b", "in", "y", 1))
    cdel(lw, dry=True, confirm=False)
    assert len([e for e in lw.ns.services.audit.list(limit=50) if e["action"] == "conversation.delete"]) == 1


def test_rate_limit_on_bulk_delete(lw):
    codes = [cdel(lw).status_code for _ in range(125)]
    assert codes.count(429) >= 1 and codes[0] == 200 and codes[:120].count(429) == 0


def test_dry_run_previews_do_not_use_the_delete_allowance(lw):
    assert all(cdel(lw, dry=True, confirm=False).status_code == 200 for _ in range(130))
    assert cdel(lw).status_code == 200


def test_delete_keys_hook_gets_the_phone_message_keys(lw):
    got = []
    lw.ns.messages.on_device_messages_deleted = lambda acct, keys: got.append((acct, sorted(keys)))
    up(lw, ("a", "in", "x", 1), ("b", "in", "y", 2))
    j = job(lw, "one", "sent")
    up(lw, ("o1", "out", "one", 0))
    star(lw, mid(lw, "b"))
    cdel(lw)
    dev = lw.dev.device_id
    assert got == [(lw.acct.id, sorted([(dev, "a"), (dev, "o1")]))]
    res = lw.ns.messages.delete_conversation(lw.acct.id, ADDR, None, True)
    assert res["device_keys"] == [] and res["deleted"] == 0
    got.clear()
    lw.client.delete(f"/api/v1/messages/{mid(lw, 'b')}", json={"confirm": "delete"}, headers=lw.csrf)
    assert got == [(lw.acct.id, [(dev, "b")])]


# ---- retention ----
def _rows(lw, table):
    from smsgw.db import schema as s
    with lw.ns.repos.messages.engine.connect() as c:
        return c.execute(getattr(s, table).select()).all()


def test_stars_and_reads_removed_with_device_and_account(lw):
    up(lw, ("a", "in", "x", 1))
    star(lw, mid(lw, "a"))
    post(lw, "/api/v1/conversations/read", {"address": ADDR})
    assert len(_rows(lw, "message_stars")) == 1 and len(_rows(lw, "conversation_reads")) == 1
    assert lw.client.delete(f"/api/v1/devices/{lw.dev.device_id}", json={"confirm": "remove"},
                            headers=lw.csrf).status_code == 200
    assert _rows(lw, "message_stars") == []
    assert len(_rows(lw, "conversation_reads")) == 1                    # per account, not per device
    lw.ns.repos.accounts.delete(lw.acct.id)
    assert _rows(lw, "conversation_reads") == [] and _rows(lw, "message_stars") == []


def test_stars_hold_no_content(lw):
    up(lw, ("a", "in", "x", 1))
    star(lw, mid(lw, "a"))
    assert set(_rows(lw, "message_stars")[0]._mapping) == {"account_id", "entry_id", "device_id", "starred_ts"}
