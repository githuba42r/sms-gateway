"""Task 71: final-review L5: a `missing` part is final, so its upload cannot bypass MMS_MAX_MESSAGE_BYTES."""
from mms.conftest import JPEG, mms_item

PATH = "/api/v1/device/messages/{}/parts/{}"


def part(o, size, ctype="image/jpeg"):
    return {"ordinal": o, "content_type": ctype, "size": size, "name": "p.jpg", "role": "content"}


def test_a_part_beyond_the_message_cap_cannot_be_uploaded_anyway(small):
    w = small                                                       # part cap 4096, message cap 8192
    assert w.inbound([mms_item("m1", parts=[part(0, 3000), part(1, 3000), part(2, 3000)])]).json["parts_needed"] == \
        {"m1": [0, 1]}
    body = JPEG + b"\x00" * (3000 - len(JPEG))
    blobs = w.ns.repos.blobs.count()
    r = w.dput(PATH.format("m1", 2), body)                          # never requested: over the per-message cap
    assert r.status_code == 200 and r.json == {"duplicate": True}
    assert w.ns.repos.blobs.count() == blobs                        # nothing stored
    m = w.ns.repos.messages.get_by_device_msg(w.dev.device_id, "m1")
    assert w.ns.repos.attachments.by_ordinal(m.id, 2).state == "missing"
    assert w.dput(PATH.format("m1", 0), body).json == {"stored": True}   # requested parts still work


def test_a_part_reported_missing_stays_missing(mw):
    mw.inbound([mms_item("m1")])
    assert mw.dput(PATH.format("m1", 0) + "/missing", b"").json == {"missing": True}
    assert mw.dput(PATH.format("m1", 0), JPEG).json == {"duplicate": True}
    assert mw.ns.repos.blobs.count() == 0


def test_store_part_refuses_a_missing_row_at_the_repository(mw):
    mw.inbound([mms_item("m1")])
    m = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "m1")
    a = mw.ns.repos.attachments.by_ordinal(m.id, 0)
    mw.ns.repos.attachments.mark_missing(a.id)
    st, _ = mw.ns.repos.attachments.store_part(a.id, "bX", m.account_id, b"cipher", "image/jpeg", b"d", 1, 10 ** 9)
    assert st == "not_requested" and mw.ns.repos.blobs.get("bX") is None

