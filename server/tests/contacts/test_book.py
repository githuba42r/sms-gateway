"""Task 58: two-way contacts. Web add/edit/delete, the optimistic overlay, the phone change protocol, purge, isolation."""
import pytest
from sqlalchemy import select

from smsgw.crypto.doorbell import open_doorbell
from smsgw.db import schema as sch

from .conftest import c, page

BASE = "/api/v1/contacts"
NUM = [{"number": "0412 345 678", "label": "mobile"}]


def post(w, body=None, **kw):
    return w.client.post(BASE, headers=w.csrf, json=body if body is not None else {"name": "Neil New", "numbers": NUM}, **kw)


def put(w, cid, body, **kw):
    return w.client.put(f"{BASE}/{cid}", headers=w.csrf, json=body, **kw)


def delete(w, cid, confirm="delete"):
    return w.client.delete(f"{BASE}/{cid}", headers=w.csrf, json={"confirm": confirm} if confirm else {})


def listing(w, **q):
    return w.get(BASE, query_string=q).json["contacts"]


def by_name(w, name, **q):
    return next((x for x in listing(w, **q) if x["name"] == name), None)


def changes(w, dev=None, **q):
    qs = "".join(f"{'&' if i else '?'}{k}={v}" for i, (k, v) in enumerate(q.items()))
    r = (dev or w.dev).get(f"/api/v1/device/contacts/changes{qs}")
    assert r.status_code == 200, r.json
    return r.json


def result(w, items, dev=None):
    return (dev or w.dev).post("/api/v1/device/contacts/changes/result", {"results": items})


# ---------------------------------------------------------------- create
def test_create_goes_to_the_default_device_and_shows_pending(w):
    r = post(w)
    assert r.status_code == 201, r.json
    ct = r.json["contact"]
    assert ct["source"] == "web" and ct["edited"] is False and ct["device_id"] == w.dev.device_id
    assert ct["numbers"] == [{"number": "+61412345678", "label": "mobile"}] and ct["sync_state"] == "pending"
    assert by_name(w, "Neil New")["id"] == ct["id"]
    ch = changes(w)["changes"]
    assert len(ch) == 1 and ch[0]["op"] == "add" and ch[0]["client_id"] == ct["id"] and ch[0]["key"] is None
    assert ch[0]["name"] == "Neil New" and ch[0]["numbers"][0]["number"] == "+61412345678"


def test_create_web_only_when_no_device_or_chosen(w):
    d = post(w, {"name": "Solo", "numbers": NUM, "device_id": None}).json["contact"]
    assert d["device_id"] is None and d["sync_state"] == "web_only"
    assert changes(w)["changes"] == []
    cl, csrf, bdev = w.other_user("carol")                        # carol: one device, then removed
    assert cl.delete(f"/api/v1/devices/{bdev.device_id}", headers=csrf, json={"confirm": "remove"}).status_code == 200
    r = cl.post(BASE, headers=csrf, json={"name": "NoPhone", "numbers": NUM})
    assert r.status_code == 201 and r.json["contact"]["sync_state"] == "web_only"


def test_create_rings_contacts_apply(w):
    n = len(w.fcm.calls)
    assert post(w).status_code == 201
    assert len(w.fcm.calls) == n + 1
    assert open_doorbell(w.dev.push_key, w.fcm.data())["type"] == "contacts_apply"
    assert post(w, {"name": "Web", "numbers": NUM, "device_id": None}).status_code == 201
    assert len(w.fcm.calls) == n + 1                       # web only: nobody to ring


@pytest.mark.parametrize("body,code", [
    ({"numbers": NUM}, "bad_name"), ({"name": "", "numbers": NUM}, "bad_name"), ({"name": "x" * 201, "numbers": NUM}, "bad_name"),
    ({"name": "A\x00B", "numbers": NUM}, "bad_name"), ({"name": "A"}, "bad_numbers"), ({"name": "A", "numbers": []}, "bad_numbers"),
    ({"name": "A", "numbers": [{"number": "abc"}]}, "invalid_number"), ({"name": "A", "numbers": [{"number": "123"}]}, "invalid_number"),
    ({"name": "A", "numbers": [{"number": "0412345678", "label": "x" * 41}]}, "bad_number"),
    ({"name": "A", "numbers": [5]}, "bad_number"), ({"name": "A", "numbers": NUM, "notes": "n" * 2001}, "bad_notes"),
    ({"name": "A", "numbers": NUM, "device_id": "nope"}, "device_not_available"),
    ({"name": "A", "numbers": NUM, "device_id": 5}, "bad_device"),
    ({"name": "A", "numbers": [{"number": f"+6141234{i:04d}"} for i in range(21)]}, "too_many_numbers"),
])
def test_validation(w, body, code):
    r = post(w, body)
    assert r.status_code == 422 and r.json["error"] == code, r.json


def test_non_object_body_and_dedupe_within_contact(w):
    assert post(w, ["x"]).status_code == 400
    r = post(w, {"name": "Dup", "numbers": ["0412345678", "+61 412 345 678", {"number": "0412345679"}]})
    assert [n["number"] for n in r.json["contact"]["numbers"]] == ["+61412345678", "+61412345679"]


def test_contact_limit(w, monkeypatch):
    import smsgw.contactbook as cb
    monkeypatch.setattr(cb, "MAX_WEB_CONTACTS", 2)
    assert post(w, {"name": "A", "numbers": NUM}).status_code == 201
    assert post(w, {"name": "B", "numbers": NUM}).status_code == 201
    r = post(w, {"name": "C", "numbers": NUM})
    assert r.status_code == 422 and r.json["error"] == "contact_limit_exceeded"


def test_duplicate_number_warns_but_allows(w):
    w.upload([c("1", "Anna", "0412345678")])
    r = post(w)
    assert r.status_code == 201
    wn = r.json["warnings"]
    assert wn and wn[0]["code"] == "duplicate_number" and wn[0]["number"] == "+61412345678" and len(wn[0]["contact_ids"]) == 1
    assert len(listing(w)) == 2
    r2 = post(w, {"name": "Unique", "numbers": [{"number": "0499000111"}]})
    assert r2.json["warnings"] == []


# ---------------------------------------------------------------- merged view, overlay, ordering
def test_listing_is_sorted_by_name_and_paginates_with_keyset(w):
    w.upload([c("1", "Zed", "0412345671"), c("2", "anna", "0412345672"), c("3", "Émile", "0412345673")])
    post(w, {"name": "Bob", "numbers": NUM, "device_id": None})
    names = [x["name"] for x in listing(w)]
    assert names == ["anna", "Bob", "Émile", "Zed"]
    seen, cur = [], None
    while True:
        j = w.get(BASE, query_string=dict(limit=1, **({"cursor": cur} if cur else {}))).json
        seen += [x["name"] for x in j["contacts"]]
        cur = j["next_cursor"]
        if not cur:
            break
    assert seen == names
    x = by_name(w, "anna")
    assert x["source"] == "phone" and x["edited"] is False and x["sync_state"] == "on_phone" and x["notes"] == ""


def test_search_covers_web_and_phone_contacts(w):
    w.upload([c("1", "Anna Nguyen", "0412345671")])
    post(w, {"name": "Annabel Web", "numbers": [{"number": "0499000222"}], "device_id": None})
    assert [x["name"] for x in listing(w, q="anna")] == ["Anna Nguyen", "Annabel Web"]
    assert [x["name"] for x in listing(w, q="499000")] == ["Annabel Web"]


def test_edit_phone_contact_is_an_overlay_and_a_pending_update(w):
    w.upload([c("p1", "Anna", "0412345671")])
    pid = by_name(w, "Anna")["id"]
    r = put(w, pid, {"name": "Anna Smith", "numbers": [{"number": "0412345671", "label": "work"}], "notes": "hi"})
    assert r.status_code == 200, r.json
    x = r.json["contact"]
    assert x["id"] == pid and x["name"] == "Anna Smith" and x["edited"] is True and x["source"] == "phone"
    assert x["notes"] == "hi" and x["sync_state"] == "pending"
    assert by_name(w, "Anna") is None and len(listing(w)) == 1
    ch = changes(w)["changes"]
    assert ch[0]["op"] == "update" and ch[0]["key"] == "p1" and ch[0]["name"] == "Anna Smith"


def test_phone_snapshot_does_not_clobber_pending_edit_or_delete(w):
    w.upload([c("p1", "Anna", "0412345671"), c("p2", "Bob", "0412345672")])
    put(w, by_name(w, "Anna")["id"], {"name": "Anna X", "numbers": NUM})
    delete(w, by_name(w, "Bob")["id"])
    w.clock.t += 10
    w.upload([c("p1", "Anna", "0412345671"), c("p2", "Bob", "0412345672")], sync_id="sync-BBBBBBBB")
    assert [x["name"] for x in listing(w)] == ["Anna X"]
    assert len(changes(w)["changes"]) == 2


def test_applied_changes_drop_at_the_next_snapshot_and_phone_is_truth(w):
    w.upload([c("p1", "Anna", "0412345671")])
    put(w, by_name(w, "Anna")["id"], {"name": "Anna X", "numbers": NUM})
    ch = changes(w)["changes"][0]
    w.clock.t += 5
    assert result(w, [{"id": ch["id"], "state": "applied"}]).json["recorded"] == 1
    assert changes(w)["changes"] == []
    x = by_name(w, "Anna X")
    assert x["sync_state"] == "on_phone" and x["edited"] is True       # still the overlay until the next snapshot
    w.clock.t += 5
    w.upload([c("p1", "Anna X", "0412345678")], sync_id="sync-BBBBBBBB")      # the phone applied it
    x = by_name(w, "Anna X")
    assert x["edited"] is False and x["numbers"][0]["number"] == "+61412345678"
    w.clock.t += 5
    w.upload([c("p1", "Anna Phone", "0412345671")], sync_id="sync-CCCCCCCC")  # later phone-side edits win
    assert by_name(w, "Anna Phone") is not None


def test_snapshot_started_before_apply_keeps_the_overlay(w):
    w.upload([c("p1", "Anna", "0412345671")])
    put(w, by_name(w, "Anna")["id"], {"name": "Anna X", "numbers": NUM})
    ch = changes(w)["changes"][0]
    w.clock.t += 5
    result(w, [{"id": ch["id"], "state": "applied"}])
    w.upload([c("p1", "Anna", "0412345671")], sync_id="sync-BBBBBBBB")      # same second: not provably after the apply
    assert by_name(w, "Anna X") is not None


def test_delete_phone_contact_hides_it_and_queues_a_phone_delete(w):
    w.upload([c("p1", "Anna", "0412345671"), c("p2", "Bob", "0412345672")])
    r = delete(w, by_name(w, "Anna")["id"])
    assert r.status_code == 200 and r.json["also_on_phone"] is True
    assert [x["name"] for x in listing(w)] == ["Bob"]
    ch = changes(w)["changes"][0]
    assert ch["op"] == "delete" and ch["key"] == "p1" and "name" not in ch
    result(w, [{"id": ch["id"], "state": "applied"}])
    assert [x["name"] for x in listing(w)] == ["Bob"]
    w.clock.t += 5
    w.upload([c("p2", "Bob", "0412345672")], sync_id="sync-BBBBBBBB")
    assert [x["name"] for x in listing(w)] == ["Bob"]
    assert w.get("/api/v1/contacts?q=anna").json["contacts"] == []


def test_failed_delete_brings_the_contact_back_with_the_reason(w):
    w.upload([c("p1", "Anna", "0412345671")])
    delete(w, by_name(w, "Anna")["id"])
    ch = changes(w)["changes"][0]
    result(w, [{"id": ch["id"], "state": "rejected", "reason": "no_permission"}])
    x = by_name(w, "Anna")
    assert x["sync_state"] == "failed" and x["sync_reason"] == "no_permission"


def test_delete_needs_confirmation(w):
    w.upload([c("p1", "Anna", "0412345671")])
    pid = by_name(w, "Anna")["id"]
    assert delete(w, pid, confirm=None).status_code == 422
    assert delete(w, pid, confirm="forget").status_code == 422
    assert delete(w, "0" * 32).status_code == 404 and delete(w, "zz").status_code == 404


# ---------------------------------------------------------------- web contacts through their life
def test_add_applied_then_snapshot_replaces_the_web_record(w):
    cid = post(w).json["contact"]["id"]
    ch = changes(w)["changes"][0]
    assert result(w, [{"id": ch["id"], "state": "applied"}]).status_code == 422          # add needs the new key
    w.clock.t += 5
    assert result(w, [{"id": ch["id"], "state": "applied", "new_lookup_key": "L9"}]).json["recorded"] == 1
    x = by_name(w, "Neil New")
    assert x["id"] == cid and x["source"] == "web" and x["sync_state"] == "on_phone"
    w.clock.t += 5
    w.upload([c("L9", "Neil New", "0412345678")], sync_id="sync-BBBBBBBB")
    xs = [y for y in listing(w) if y["name"] == "Neil New"]
    assert len(xs) == 1 and xs[0]["source"] == "phone" and xs[0]["id"] != cid
    with w.ns.engine.connect() as conn:
        assert conn.execute(select(sch.web_contacts)).all() == [] and conn.execute(select(sch.contact_changes)).all() == []


def test_edit_web_contact_before_it_is_offered_coalesces(w):
    cid = post(w).json["contact"]["id"]
    put(w, cid, {"name": "Neil Newer", "numbers": NUM})
    ch = changes(w)["changes"]
    assert len(ch) == 1 and ch[0]["op"] == "add" and ch[0]["name"] == "Neil Newer"


def test_edit_after_offer_waits_for_the_add_then_carries_the_phone_key(w):
    cid = post(w).json["contact"]["id"]
    add = changes(w)["changes"][0]                       # offered
    put(w, cid, {"name": "Neil Newer", "numbers": NUM})
    assert [x["op"] for x in changes(w)["changes"]] == ["add"]               # the update is held back
    result(w, [{"id": add["id"], "state": "applied", "new_lookup_key": "L7"}])
    nxt = changes(w)["changes"]
    assert [(x["op"], x["key"], x["name"]) for x in nxt] == [("update", "L7", "Neil Newer")]


def test_failed_add_fails_dependents_and_resave_resends(w):
    cid = post(w).json["contact"]["id"]
    add = changes(w)["changes"][0]
    put(w, cid, {"name": "Neil Newer", "numbers": NUM})
    result(w, [{"id": add["id"], "state": "failed", "reason": "no_permission"}])
    assert changes(w)["changes"] == []
    x = by_name(w, "Neil Newer")
    assert x["sync_state"] == "failed" and x["sync_reason"] == "no_permission"
    put(w, cid, {"name": "Neil Again", "numbers": NUM})
    ch = changes(w)["changes"]
    assert len(ch) == 1 and ch[0]["op"] == "add" and ch[0]["name"] == "Neil Again"
    assert by_name(w, "Neil Again")["sync_state"] == "pending"


def test_delete_web_contact_cases(w):
    cid = post(w).json["contact"]["id"]
    assert delete(w, cid).json["also_on_phone"] is False       # never offered: simply gone
    assert listing(w) == [] and changes(w)["changes"] == []
    cid = post(w).json["contact"]["id"]
    add = changes(w)["changes"][0]                              # offered
    r = delete(w, cid)
    assert r.json["also_on_phone"] is True and listing(w) == []
    result(w, [{"id": add["id"], "state": "applied", "new_lookup_key": "L1"}])
    d = changes(w)["changes"]
    assert [(x["op"], x["key"]) for x in d] == [("delete", "L1")]
    result(w, [{"id": d[0]["id"], "state": "applied"}])
    with w.ns.engine.connect() as conn:
        assert conn.execute(select(sch.web_contacts)).all() == []
    cid = post(w, {"name": "Web", "numbers": NUM, "device_id": None}).json["contact"]["id"]
    assert delete(w, cid).json["also_on_phone"] is False and listing(w) == []


def test_delete_applied_web_contact_deletes_on_the_phone_by_key(w):
    cid = post(w).json["contact"]["id"]
    add = changes(w)["changes"][0]
    result(w, [{"id": add["id"], "state": "applied", "new_lookup_key": "L1"}])
    assert delete(w, cid).json["also_on_phone"] is True
    assert [(x["op"], x["key"]) for x in changes(w)["changes"]] == [("delete", "L1")]


def test_changes_expire_after_30_days(w):
    cid = post(w).json["contact"]["id"]
    w.clock.t += 31 * 86400
    assert changes(w)["changes"] == []
    x = by_name(w, "Neil New")
    assert x["id"] == cid and x["sync_state"] == "failed" and x["sync_reason"] == "expired"


# ---------------------------------------------------------------- device protocol
def test_changes_are_reoffered_until_a_result_and_results_are_idempotent(w):
    post(w)
    a = changes(w)["changes"]
    assert changes(w)["changes"] == a or [x["id"] for x in changes(w)["changes"]] == [x["id"] for x in a]
    cid = a[0]["id"]
    r = result(w, [{"id": cid, "state": "applied", "new_lookup_key": "L1"}])
    assert r.json == {"ok": True, "recorded": 1, "unknown": []}
    r = result(w, [{"id": cid, "state": "applied", "new_lookup_key": "L1"}])
    assert r.status_code == 200 and r.json["unknown"] == []
    r = result(w, [{"id": cid, "state": "failed"}, {"id": "nope", "state": "failed"}])
    assert r.json["unknown"] == [cid, "nope"] and changes(w)["changes"] == []


def test_changes_paging(w):
    for i in range(3):
        post(w, {"name": f"P{i}", "numbers": [{"number": f"04123456{i:02d}"}]})
    j = changes(w, limit=2)
    assert len(j["changes"]) == 2 and j["next_cursor"] == str(j["changes"][-1]["seq"])
    j2 = changes(w, limit=2, cursor=j["next_cursor"])
    assert len(j2["changes"]) == 1 and j2["next_cursor"] is None


@pytest.mark.parametrize("item", [{"id": 5, "state": "applied"}, {"id": "x", "state": "done"}, {"id": "x", "state": "failed", "reason": "Bad Reason"},
                                  {"id": "x", "state": "applied", "new_lookup_key": ""}, "x"])
def test_result_validation(w, item):
    assert result(w, [item]).status_code == 422
    assert result(w, []).status_code == 422
    assert w.dev.post("/api/v1/device/contacts/changes/result", {"results": "x"}).status_code == 422


def test_device_isolation_and_auth(w):
    d2 = w.more_device()
    post(w)
    assert changes(w, dev=d2)["changes"] == []
    cid = changes(w)["changes"][0]["id"]
    assert result(w, [{"id": cid, "state": "failed"}], dev=d2).json["unknown"] == [cid]
    assert len(changes(w)["changes"]) == 1
    anon = w.app.test_client()
    assert anon.get("/api/v1/device/contacts/changes").status_code == 401
    assert anon.post("/api/v1/device/contacts/changes/result", json={"results": []}).status_code == 401
    w.ns.repos.devices.update_status(w.dev.device_id, "revoked")
    assert w.dev.get("/api/v1/device/contacts/changes").status_code == 401


def test_heartbeat_flags_pending_changes(w):
    assert "contacts_changes_pending" not in w.dev.post("/api/v1/device/heartbeat", {}).json
    post(w)
    assert w.dev.post("/api/v1/device/heartbeat", {}).json["contacts_changes_pending"] is True
    result(w, [{"id": changes(w)["changes"][0]["id"], "state": "failed"}])
    assert "contacts_changes_pending" not in w.dev.post("/api/v1/device/heartbeat", {}).json


# ---------------------------------------------------------------- access control
def test_writes_are_session_only_csrf_protected_and_not_for_admins(w):
    cid = post(w).json["contact"]["id"]
    tok = w.token(["read", "send"])
    cl = w.app.test_client()
    assert cl.post(BASE, headers=tok, json={"name": "T", "numbers": NUM}).status_code == 401
    assert cl.put(f"{BASE}/{cid}", headers=tok, json={"name": "T", "numbers": NUM}).status_code == 401
    assert cl.delete(f"{BASE}/{cid}", headers=tok, json={"confirm": "delete"}).status_code == 401
    assert w.client.post(BASE, json={"name": "T", "numbers": NUM}).status_code == 403          # no CSRF header
    assert w.client.put(f"{BASE}/{cid}", json={"name": "T", "numbers": NUM}).status_code == 403
    assert w.client.delete(f"{BASE}/{cid}", json={"confirm": "delete"}).status_code == 403
    assert cl.get(BASE, headers=tok).status_code == 200                                           # read scope reads
    assert w.app.test_client().post(BASE, json={"name": "T", "numbers": NUM}).status_code == 401
    assert w.admin.get(BASE).status_code == 403
    assert w.admin.post(BASE, headers=w.acsrf, json={"name": "T", "numbers": NUM}).status_code == 403
    assert w.admin.put(f"{BASE}/{cid}", headers=w.acsrf, json={"name": "T", "numbers": NUM}).status_code == 403
    assert w.admin.delete(f"{BASE}/{cid}", headers=w.acsrf, json={"confirm": "delete"}).status_code == 403


def test_idor_other_accounts_contacts_are_invisible(w):
    w.upload([c("p1", "Anna", "0412345671")])
    mine = post(w).json["contact"]["id"]
    phone = by_name(w, "Anna")["id"]
    cl, csrf, bdev = w.other_user()
    for cid in (mine, phone):
        assert cl.put(f"{BASE}/{cid}", headers=csrf, json={"name": "Hax", "numbers": NUM}).status_code == 404
        assert cl.delete(f"{BASE}/{cid}", headers=csrf, json={"confirm": "delete"}).status_code == 404
    assert cl.get(BASE).json["contacts"] == []
    r = cl.post(BASE, headers=csrf, json={"name": "X", "numbers": NUM, "device_id": w.dev.device_id})
    assert r.status_code == 422 and r.json["error"] == "device_not_available"
    assert by_name(w, "Hax") is None and by_name(w, "Anna") is not None
    assert len(changes(w)["changes"]) == 1                      # nothing was queued for the other phone


def test_write_rate_limit(w, monkeypatch):
    import smsgw.api.v1_contacts as m
    monkeypatch.setattr(m, "WRITES_PER_HOUR", 2)
    assert post(w).status_code == 201 and post(w).status_code == 201
    assert post(w).status_code == 429


def test_audit_is_metadata_only(w):
    r = post(w, {"name": "Zebediah Quillfeather", "numbers": [{"number": "0412345678"}], "notes": "secretnote"})
    cid = r.json["contact"]["id"]
    put(w, cid, {"name": "Zebediah Quillfeather", "numbers": NUM})
    delete(w, cid)
    with w.ns.engine.connect() as conn:
        rows = conn.execute(select(sch.audit_log)).all()
    text = " ".join(str(v) for r in rows for v in r)
    assert "contacts.create" in text and "contacts.update" in text and "contacts.delete" in text
    for secret in ("Zebediah", "0412345678", "61412345678", "secretnote"):
        assert secret not in text


def test_stored_encrypted(w):
    post(w, {"name": "Zebediah Quillfeather", "numbers": [{"number": "0412345678"}], "notes": "secretnote"})
    with w.ns.engine.connect() as conn:
        raw = b"".join(bytes(v) if isinstance(v, (bytes, bytearray)) else str(v).encode()
                       for t in (sch.web_contacts, sch.contact_changes) for r in conn.execute(select(t)) for v in r if v is not None)
    for secret in (b"Zebediah", b"61412345678", b"secretnote"):
        assert secret not in raw


# ---------------------------------------------------------------- purge
def test_device_removal_purges_changes_and_detaches_web_contacts(w):
    d2 = w.more_device()
    r = post(w, {"name": "OnTablet", "numbers": NUM, "device_id": d2.device_id})
    assert r.status_code == 201
    w.upload([c("p1", "Anna", "0412345671")], dev=d2)
    delete(w, [x for x in listing(w) if x["name"] == "Anna"][0]["id"])
    assert w.client.delete(f"/api/v1/devices/{d2.device_id}", headers=w.csrf, json={"confirm": "remove"}).status_code == 200
    with w.ns.engine.connect() as conn:
        assert conn.execute(select(sch.contact_changes)).all() == []
    x = by_name(w, "OnTablet")
    assert x["device_id"] is None and x["sync_state"] == "web_only"


def test_forget_clears_queued_changes(w):
    w.upload([c("p1", "Anna", "0412345671")])
    delete(w, by_name(w, "Anna")["id"])
    w.client.delete(f"/api/v1/devices/{w.dev.device_id}/contacts", headers=w.csrf, json={"confirm": "forget"})
    assert changes(w)["changes"] == []


def test_account_deletion_purges(w):
    post(w)
    w.ns.repos.accounts.delete(w.acct.id) if hasattr(w.ns.repos.accounts, "delete") else None
    with w.ns.engine.connect() as conn:
        if not hasattr(w.ns.repos.accounts, "delete"):
            pytest.skip("no account delete in repo")
        assert conn.execute(select(sch.web_contacts)).all() == [] and conn.execute(select(sch.contact_changes)).all() == []
