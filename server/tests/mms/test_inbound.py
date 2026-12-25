"""MMS S4: received MMS metadata (parts_needed), part PUT / missing, tombstones, Message-ID matching, live, webhooks."""
import json

import pytest

from mms.conftest import GIF, JPEG, PEER, SVG, mms_item, sha

PATH = "/api/v1/device/messages/{}/parts/{}"


def part(o, ctype="image/jpeg", size=len(JPEG), name="p.jpg", role="content", **kw):
    return {"ordinal": o, "content_type": ctype, "size": size, "name": name, "role": role, **kw}


def thread(w, number=PEER):
    return w.client.get(f"/api/v1/messages?conversation={number.replace('+', '%2B')}", headers=w.csrf).json["messages"]


def test_metadata_upload_stores_pending_parts_and_answers_parts_needed(mw):
    r = mw.inbound([mms_item("m1", parts=[part(0), part(1, "text/vcard", 40, "c.vcf"),
                                          part(2, size=300, role="thumb", thumb_of=0)], subject="Pics")])
    assert r.status_code == 200
    assert r.json == {"stored": 1, "duplicates": 0, "matched": 0, "acked": ["m1"], "parts_needed": {"m1": [0, 1, 2]}}
    m = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "m1")
    assert m.kind == "mms" and m.parts_pending == 3 and b"Pics" not in m.subject_enc
    e = thread(mw)[0]
    assert e["kind"] == "mms" and e["subject"] == "Pics" and e["body"] == "hi there"
    assert [(a["state"], a["has_thumb"]) for a in e["attachments"]] == [("pending", False), ("pending", False)]
    assert e["attachments"][1]["content_type"] == "text/vcard"


def test_sms_batches_keep_their_exact_response_shape(mw):
    r = mw.inbound([{"device_msg_id": "s1", "direction": "in", "address": PEER, "body": "x", "sim_subscription_id": 1,
                     "ts_ms": 1}])
    assert set(r.json) == {"stored", "duplicates", "matched", "acked"}


def test_reupload_is_resumable(mw):
    item = mms_item("m1", parts=[part(0), part(1, "image/gif", len(GIF), "g.gif")])
    assert mw.inbound([item]).json["parts_needed"] == {"m1": [0, 1]}
    assert mw.dput(PATH.format("m1", 0), JPEG).json == {"stored": True}
    r = mw.inbound([item])
    assert r.json["duplicates"] == 1 and r.json["parts_needed"] == {"m1": [1]}


def test_part_put_stores_ciphertext_and_counts_down(mw, ):
    mw.inbound([mms_item("m1", parts=[part(0), part(1, "image/gif", len(GIF), "g.gif")])])
    assert mw.dput(PATH.format("m1", 0), JPEG).json == {"stored": True}
    assert mw.dput(PATH.format("m1", 0), JPEG).json == {"duplicate": True}
    m = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "m1")
    assert m.parts_pending == 1
    a = mw.ns.repos.attachments.by_ordinal(m.id, 0)
    assert a.state == "ready" and JPEG[16:80] not in mw.ns.repos.blobs.get(a.blob_id)
    r = mw.client.get(f"/api/v1/attachments/{a.id}", headers=mw.csrf)
    assert r.status_code == 200 and r.data == JPEG and r.headers["Content-Type"] == "image/jpeg"
    assert mw.dput(PATH.format("m1", 1), GIF).json == {"stored": True}
    assert mw.ns.repos.messages.get(m.id).parts_pending == 0


def test_part_errors(small):
    w = small
    w.inbound([mms_item("m1", parts=[part(0), part(1, size=5000)])])
    assert w.dput(PATH.format("m1", 0), JPEG[:-1]).json["error"] == "size_mismatch"
    assert w.dput(PATH.format("m1", 9), JPEG).status_code == 404
    assert w.dput(PATH.format("nope", 0), JPEG).status_code == 404
    r = w.dput(PATH.format("m1", 1), b"\xff\xd8\xff" + b"0" * 4997)          # over MMS_MAX_PART_BYTES (4096)
    assert r.status_code == 413 and r.json["error"] == "payload_too_large"


def test_oversize_parts_are_never_requested(small):
    w = small                                                                # part cap 4096, message cap 8192
    r = w.inbound([mms_item("m1", parts=[part(0, size=5000), part(1, size=3000), part(2, size=3000), part(3, size=3000)])])
    assert r.json["parts_needed"] == {"m1": [1, 2]}
    states = [a["state"] for a in thread(w)[0]["attachments"]]
    assert states == ["missing", "pending", "pending", "missing"]


def test_quota_refuses_the_part_with_507_and_marks_it_missing(small):
    w = small                                                                # quota 6000 ciphertext bytes
    w.inbound([mms_item("m1", parts=[part(0), part(1), part(2)])])
    assert w.dput(PATH.format("m1", 0), JPEG).status_code == 200
    assert w.dput(PATH.format("m1", 1), JPEG).status_code == 200
    r = w.dput(PATH.format("m1", 2), JPEG)
    assert r.status_code == 507 and r.json["error"] == "quota_exceeded"
    m = w.ns.repos.messages.get_by_device_msg(w.dev.device_id, "m1")
    assert w.ns.repos.attachments.by_ordinal(m.id, 2).state == "missing" and m.parts_pending == 0
    assert thread(w)[0]["body"] == "hi there"                                # the text is kept


def test_missing_route(mw):
    mw.inbound([mms_item("m1")])
    p = PATH.format("m1", 0) + "/missing"
    assert mw.dput(p, b"").json == {"missing": True}
    assert thread(mw)[0]["attachments"][0]["state"] == "missing"
    m = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "m1")
    assert m.parts_pending == 0
    assert mw.inbound([mms_item("m1")]).json["parts_needed"] == {"m1": []}


def test_stored_type_comes_from_the_bytes(mw):
    mw.inbound([mms_item("m1", parts=[part(0, "image/svg+xml", len(SVG), "x.svg"), part(1, "image/png", len(JPEG)),
                                      part(2, "text/html", 12, "a.html")])])
    mw.dput(PATH.format("m1", 0), SVG)
    mw.dput(PATH.format("m1", 1), JPEG)                                       # declared png, bytes jpeg
    mw.dput(PATH.format("m1", 2), b"<b>hello</b>")
    types = [a["content_type"] for a in thread(mw)[0]["attachments"]]
    assert types == ["application/octet-stream", "image/jpeg", "application/octet-stream"]
    a = thread(mw)[0]["attachments"][0]
    r = mw.client.get(f"/api/v1/attachments/{a['id']}", headers=mw.csrf)
    assert r.headers["Content-Type"] == "application/octet-stream"
    assert r.headers["Content-Disposition"].startswith("attachment;")
    assert r.headers["Content-Security-Policy"].startswith("sandbox")


def test_signature_authenticates_the_part_bytes(mw):
    mw.inbound([mms_item("m1")])
    path = PATH.format("m1", 0)
    h = mw.dev.headers("PUT", path, JPEG)
    h["Content-Type"] = "application/octet-stream"
    tampered = JPEG[:-1] + b"\x00"
    r = mw.dev.c.put(path, data=tampered, headers=h)
    assert r.status_code == 401
    assert mw.ns.repos.blobs.count() == 0


def test_tombstoned_message_and_parts_never_come_back(mw):
    mw.inbound([mms_item("m1")])
    mid = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "m1").id
    r = mw.client.delete(f"/api/v1/messages/{mid}", headers=mw.csrf, json={"confirm": "delete"})
    assert r.status_code == 200
    r = mw.inbound([mms_item("m1")])
    assert r.json["stored"] == 0 and r.json["parts_needed"] == {"m1": []}
    r = mw.dput(PATH.format("m1", 0), JPEG)
    assert r.status_code == 410 and r.json["error"] == "deleted"
    assert mw.ns.repos.blobs.count() == 0


def test_group_mms_participants(mw):
    r = mw.inbound([mms_item("g1", participants=["0433 333 333", PEER, "+61444444444", "0433333333"])])
    assert r.status_code == 200
    e = thread(mw)[0]
    assert e["participants"] == ["+61433333333", "+61444444444"]          # sender and duplicates dropped
    m = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "g1")
    assert b"61433333333" not in m.participants_enc


@pytest.mark.parametrize("field,value,code", [
    ("parts", "x", "bad_parts"), ("parts", [{"ordinal": 0}], "bad_parts"),
    ("parts", [part(0), part(0)], "bad_parts"), ("parts", [part(i) for i in range(21)], "bad_parts"),
    ("parts", [part(0, role="thumb", thumb_of=0)], "bad_parts"), ("parts", [part(0, role="x")], "bad_parts"),
    ("parts", [part(0, size=0)], "bad_parts"), ("parts", [part(0, role="thumb", thumb_of=5)], "bad_parts"),
    ("participants", ["+614"] * 21, "bad_participants"), ("participants", "x", "bad_participants"),
    ("participants", [""], "bad_participants"), ("subject", "s" * 201, "bad_subject"),
    ("mms_message_id", "m" * 129, "bad_mms_message_id"), ("kind", "fax", "bad_kind"),
])
def test_metadata_validation_is_all_or_nothing(mw, field, value, code):
    good = mms_item("ok1")
    bad = mms_item("bad1", **{field: value})
    r = mw.inbound([good, bad])
    assert r.status_code == 422 and r.json["error"] == code, r.json
    assert mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "ok1") is None


def test_live_events_new_then_updated_when_the_last_part_arrives(tmp_path):
    from live.conftest import LiveWorld
    from mms.conftest import MmsWorld

    class W(MmsWorld, LiveWorld):
        pass
    lw = W(tmp_path)
    try:
        s = lw.stream()
        lw.inbound([mms_item("m1", parts=[part(0), part(1)])])
        new = s.wait_event("message.new")
        mid = new["data"]["message_ids"][0]
        PUT = PATH.format("m1", 0)
        lw.dput(PUT, JPEG)
        s.drain(0.3)
        assert not s.events("message.updated")
        lw.dput(PATH.format("m1", 1), JPEG)
        ev = s.wait_event("message.updated")
        assert ev["data"] == {"id": mid, "reason": "parts"}
        assert "jpg" not in s.raw and sha(JPEG) not in s.raw
        s.close()
    finally:
        lw.hub.close_all()


def test_received_webhook_has_attachment_metadata(mw):
    r = mw.client.post("/api/v1/webhooks", headers=mw.csrf,
                       json={"url": "https://hooks.example.com/r", "events": ["message.received"]})
    mw.inbound([mms_item("m1", subject="S")])
    d = mw.ns.repos.webhooks.list_deliveries(r.json["id"])[0]
    m = json.loads(mw.ns.services.crypto.decrypt(d.payload_enc, d.id.encode()))["message"]
    assert m["kind"] == "mms" and m["subject"] == "S" and m["attachments"][0]["state"] == "pending"
    assert m["attachments"][0]["url"].startswith("https://sms.example.com/api/v1/attachments/")


def test_phone_side_out_mms_from_the_default_app_is_stored(mw):
    r = mw.inbound([mms_item("o1", direction="out", mms_message_id="<other@mmsc>")])
    assert r.json["stored"] == 1 and r.json["parts_needed"] == {"o1": [0]}


def test_deleted_mms_job_tombstones_its_sent_copy_by_message_id(mw):
    aid = mw.staged()
    jid = mw.send([aid], text="").json["jobs"][0]["id"]
    mw.pull()
    mw.dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "sent", "mms_message_id": "<mid-9@x>"})
    assert mw.client.delete(f"/api/v1/messages/{jid}", headers=mw.csrf, json={"confirm": "delete"}).status_code == 200
    assert mw.ns.repos.blobs.count() == 0
    r = mw.inbound([mms_item("copy", direction="out", body="", mms_message_id="<mid-9@x>")])
    assert r.json["stored"] == 0 and r.json["parts_needed"] == {"copy": []}
    assert mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "copy") is None


def test_part_put_rate_limit(mw):
    mw.inbound([mms_item("m1")])
    codes = [mw.dput(PATH.format("m1", 5), b"x").status_code for _ in range(121)]
    assert codes[:120] == [404] * 120 and codes[120] == 429
