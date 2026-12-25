"""MMS x Tasks 55/56 (merge of feature/mms-server-web into feature/phase1): the conversation bulk delete removes MMS bytes in
its own transaction and tombstones MMS jobs by Message-ID, starred MMS survive a bulk delete, unread counts include received
MMS, and the SMS Sent-copy heuristic never crosses kinds (an SMS upload cannot absorb an MMS job, nor claim its tombstone)."""
from mms.conftest import JPEG, PEER, mms_item

PATH = "/api/v1/device/messages/{}/parts/{}"
MID = "<mid-merge@mmsc.example>"


def _now_ms(w):
    return int(w.clock.t * 1000)


def _received(w, dmid="m1", ts=None):
    r = w.inbound([mms_item(dmid, ts=ts if ts is not None else _now_ms(w) - 1000)])
    assert r.status_code == 200, r.json
    assert w.dput(PATH.format(dmid, 0), JPEG).json == {"stored": True}
    return w.ns.repos.messages.get_by_device_msg(w.dev.device_id, dmid)


def _sent_mms(w, text="caption", mms_id=MID):
    jid = w.send([w.staged()], text=text).json["jobs"][0]["id"]
    w.pull()
    r = w.dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "sent", "mms_message_id": mms_id})
    assert r.status_code == 200, r.json
    return jid


def _bulk(w, dry=False):
    return w.client.post("/api/v1/conversations/delete", headers=w.csrf,
                         json={"address": PEER, "scope": "all", "dry_run": dry, "confirm": "delete"})


def _star(w, eid):
    assert w.client.put(f"/api/v1/messages/{eid}/star", headers=w.csrf).status_code == 200


def test_bulk_delete_removes_mms_bytes_in_the_same_transaction(mw):
    _received(mw)
    _sent_mms(mw)
    assert mw.ns.repos.blobs.count() == 2
    assert _bulk(mw, dry=True).json["deleted"] == 2
    r = _bulk(mw)
    assert r.status_code == 200 and r.json["deleted"] == 2, r.json
    assert mw.ns.repos.blobs.count() == 0 and mw.ns.repos.attachments.count() == 0     # no sweep needed


def test_bulk_deleted_mms_job_is_tombstoned_by_message_id(mw):
    jid = _sent_mms(mw)
    assert _bulk(mw).json["deleted"] == 1
    assert mw.ns.repos.jobs.get(jid) is None
    # the phone's Sent copy of the deleted MMS arrives later: ignored (deleted), never stored, no parts requested
    r = mw.inbound([mms_item("sent-copy", direction="out", body="caption", mms_message_id=MID)])
    assert r.status_code == 200 and r.json["stored"] == 0 and r.json["parts_needed"] == {"sent-copy": []}
    assert mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "sent-copy") is None


def test_bulk_deleted_received_mms_is_not_stored_again(mw):
    _received(mw)
    assert _bulk(mw).json["deleted"] == 1
    r = mw.inbound([mms_item("m1")])
    assert r.json["stored"] == 0 and r.json["parts_needed"] == {"m1": []}
    assert mw.dput(PATH.format("m1", 0), JPEG).status_code == 410            # the phone drops the part


def test_starred_mms_survive_a_bulk_delete(mw):
    m = _received(mw)
    jid = _sent_mms(mw)
    _received(mw, "m2")
    _star(mw, m.id)
    _star(mw, jid)
    r = _bulk(mw)
    assert r.json["deleted"] == 1 and r.json["kept_starred"] == 2, r.json
    assert mw.ns.repos.messages.get(m.id) is not None and mw.ns.repos.jobs.get(jid) is not None
    assert mw.ns.repos.blobs.count() == 2                                     # only m2's bytes went
    msgs = mw.client.get("/api/v1/messages?conversation=" + PEER.replace("+", "%2B")).json["messages"]
    assert {e["id"] for e in msgs} == {m.id, jid}
    assert all(e["kind"] == "mms" and e["starred"] and e["attachments"] for e in msgs)


def test_unread_counts_include_received_mms(mw):
    _received(mw, "m1")
    _received(mw, "m2")
    rows = mw.client.get("/api/v1/conversations").json["conversations"]
    assert rows[0]["unread"] == 2
    assert mw.client.post("/api/v1/conversations/read", headers=mw.csrf, json={"address": PEER}).status_code == 200
    assert mw.client.get("/api/v1/conversations").json["conversations"][0]["unread"] == 0


def _sms_upload(w, dmid, body, ts):
    return w.inbound([{"device_msg_id": dmid, "direction": "out", "address": PEER, "body": body,
                       "sim_subscription_id": 1, "ts_ms": ts}])


def test_sms_sent_copy_never_absorbs_an_mms_job(mw):
    jid = mw.send([mw.staged()], text="same words").json["jobs"][0]["id"]
    j = mw.ns.repos.jobs.get(jid)
    r = _sms_upload(mw, "sms-1", "same words", j.created_ts * 1000 + 2000)
    assert r.json["matched"] == 0 and r.json["stored"] == 1, r.json
    assert mw.ns.repos.jobs.get(jid).matched_device_msg_id is None
    # and the stored SMS is not hidden as a "duplicate" of the MMS job: both entries show
    msgs = mw.client.get("/api/v1/messages?conversation=" + PEER.replace("+", "%2B")).json["messages"]
    assert {e["id"] for e in msgs} >= {jid, mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "sms-1").id}


def test_sms_job_still_matches_its_sms_sent_copy(mw):
    r = mw.client.post("/api/v1/messages", headers=mw.csrf, json={"to": PEER, "text": "plain text"})
    jid = r.json["jobs"][0]["id"]
    j = mw.ns.repos.jobs.get(jid)
    assert _sms_upload(mw, "sms-2", "plain text", j.created_ts * 1000 + 1000).json["matched"] == 1


def test_mms_sent_copy_never_absorbs_an_sms_job(mw):
    r = mw.client.post("/api/v1/messages", headers=mw.csrf, json={"to": PEER, "text": "words"})
    jid = r.json["jobs"][0]["id"]
    j = mw.ns.repos.jobs.get(jid)
    r = mw.inbound([mms_item("mms-out", direction="out", body="words", ts=j.created_ts * 1000 + 1000,
                             mms_message_id="<other@mmsc>")])
    assert r.json["matched"] == 0 and r.json["stored"] == 1, r.json
    assert mw.ns.repos.jobs.get(jid).matched_device_msg_id is None


def test_sms_upload_cannot_claim_a_deleted_mms_jobs_tombstone(mw):
    jid = _sent_mms(mw, text="hello there")
    j = mw.ns.repos.jobs.get(jid)
    assert mw.client.delete(f"/api/v1/messages/{jid}", headers=mw.csrf, json={"confirm": "delete"}).status_code == 200
    r = _sms_upload(mw, "sms-3", "hello there", j.created_ts * 1000 + 1000)
    assert r.json["stored"] == 1 and r.json.get("matched") == 0, r.json
