"""MMS S3: POST /api/v1/messages with attachments, mms_send gating, signed manifest, device attachment GET, report."""
import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from mms.conftest import JPEG, LIMIT, PEER, PNG, mms_item, sha


def verify_manifest(w, r):
    key = serialization.load_pem_public_key(w.ns.services.pairing.public_payload()["pk"].encode())
    key.verify(base64.b64decode(r.headers["X-Manifest-Signature"]), r.data, padding.PKCS1v15(), hashes.SHA256())


def test_send_mms_queues_kind_mms_job_and_takes_over_the_upload(mw):
    aid = mw.staged()
    r = mw.send([aid], text="look at this", subject="Holiday")
    assert r.status_code == 202, r.json
    jid = r.json["jobs"][0]["id"]
    j = mw.ns.repos.jobs.get(jid)
    assert j.kind == "mms" and j.subject_enc and b"Holiday" not in j.subject_enc
    a = mw.ns.repos.attachments.get(aid)
    assert (a.job_id, a.state, a.expires_ts, a.device_id, a.ordinal) == (jid, "ready", None, mw.dev.device_id, 0)


def test_signed_manifest_carries_kind_subject_and_attachment_digests(mw):
    a1, a2 = mw.staged(), mw.staged(PNG, "image/png", "b.png")
    mw.send([a2, a1], text="", subject="Hi")
    r = mw.pull()
    assert r.status_code == 200
    verify_manifest(mw, r)
    m = json.loads(r.data)
    assert m["kind"] == "mms" and m["subject"] == "Hi" and m["text"] == ""
    assert [x["id"] for x in m["attachments"]] == [a2, a1]                 # the order the user chose
    assert m["attachments"][0] == {"id": a2, "content_type": "image/png", "size": len(PNG), "sha256": sha(PNG),
                                   "name": "b.png"}
    assert m["attachments"][1]["sha256"] == sha(JPEG)
    assert r.data == json.dumps(m, sort_keys=True, separators=(",", ":")).encode()      # compact, sorted keys
    assert m["lease_expires"] == int(mw.clock.t) + 600                     # LEASE_MMS_S, not the 120 s SMS lease


def test_sms_manifest_has_no_kind(mw):
    assert mw.client.post("/api/v1/messages", headers=mw.csrf, json={"to": PEER, "text": "plain"}).status_code == 202
    m = json.loads(mw.pull().data)
    assert "kind" not in m and "attachments" not in m and m["lease_expires"] == int(mw.clock.t) + 120


def test_device_without_mms_send_is_refused_up_front(mw):
    mw.enable(mw.dev, send=False)
    aid = mw.staged()
    r = mw.send([aid])
    assert r.status_code == 409 and r.json["error"] == "device_lacks_mms"
    assert mw.ns.repos.attachments.get(aid).state == "staged"


def test_old_app_never_leases_an_mms_job(mw):
    aid = mw.staged()
    jid = mw.send([aid]).json["jobs"][0]["id"]
    mw.enable(mw.dev, send=False)                     # Beta toggle switched off after the job was queued
    assert mw.client.post("/api/v1/messages", headers=mw.csrf, json={"to": PEER, "text": "sms"}).status_code == 202
    m = json.loads(mw.pull().data)
    assert m["text"] == "sms" and "kind" not in m        # the SMS behind it is leased, the MMS is skipped
    assert mw.pull().status_code == 204
    assert mw.ns.repos.jobs.get(jid).state == "queued"
    mw.clock.t += 86400 + 1
    mw.ns.jobs.expire_sweep(int(mw.clock.t))
    j = mw.ns.repos.jobs.get(jid)
    assert (j.state, j.failure_reason) == ("failed", "device_lacks_mms")


def test_validation_errors(small):
    w = small
    ids = [w.staged(b"a", "text/plain", None) for _ in range(4)]
    r = w.send(ids)
    assert r.status_code == 422 and r.json["error"] == "too_many_attachments"
    assert w.send(["nope"]).json["error"] == "unknown_attachment"
    assert w.send([ids[0], ids[0]]).json["error"] == "unknown_attachment"
    assert w.send("notalist").json["error"] == "unknown_attachment"
    assert w.send([ids[0]], subject="x" * 41).json["error"] == "bad_subject"
    r = w.client.post("/api/v1/messages", headers=w.csrf, json={"to": PEER, "text": "x", "subject": "s"})
    assert r.json["error"] == "bad_subject"
    r = w.client.post("/api/v1/messages", headers=w.csrf, json={"to": PEER, "text": "", "attachments": []})
    assert r.json["error"] == "empty_text"                                   # no attachments: an SMS needs text


def test_text_may_be_empty_with_attachments(mw):
    r = mw.client.post("/api/v1/messages", headers=mw.csrf, json={"to": PEER, "attachments": [mw.staged()]})
    assert r.status_code == 202


def test_size_check_against_the_sims_reported_limit(mw):
    mw.enable(mw.dev, limit=len(JPEG) + 2048 + 4)
    aid = mw.staged()
    r = mw.send([aid], text="12345")                        # 1 byte over: size + text + 2 KiB overhead
    assert r.status_code == 422 and r.json == {"error": "mms_too_large", "detail": str(len(JPEG) + 2048 + 4)}
    assert mw.send([aid], text="1234").status_code == 202


def test_size_check_uses_the_fallback_when_the_limit_is_unknown(tmp_path):
    from mms.conftest import MmsWorld
    w = MmsWorld(tmp_path, settings={"mms_send_fallback_limit": 3000})
    r = w.dev.post("/api/v1/device/heartbeat", {"caps": ["mms_send"], "sims": [{"subscription_id": 1, "number": "",
                                                                                 "mms_max_bytes": None}]})
    assert r.status_code == 200
    r = w.send([w.staged(b"\xff\xd8\xff" + b"0" * 1000)], text="")
    assert r.json == {"error": "mms_too_large", "detail": "3000"}


def test_multi_recipient_jobs_share_one_blob(mw):
    aid = mw.staged()
    thumb = mw.upload(JPEG[:600], "image/jpeg", None, thumb_of=aid).json["id"]
    r = mw.send([aid], to=[PEER, "+61433333333", "+61444444444"])
    assert r.status_code == 202 and len(r.json["jobs"]) == 3
    blobs = {mw.ns.repos.attachments.get(aid).blob_id}
    for j in r.json["jobs"]:
        rows = mw.ns.repos.attachments.for_job(j["id"])
        assert [x.role for x in rows] == ["content", "thumb"]
        blobs |= {x.blob_id for x in rows if x.role == "content"}
    assert len(blobs) == 1 and mw.ns.repos.blobs.count() == 2              # one content blob + one thumb blob
    assert mw.ns.repos.attachments.get(thumb).job_id == r.json["jobs"][0]["id"]


def test_idempotent_replay_does_not_consume_twice(mw):
    aid = mw.staged()
    h = dict(mw.csrf, **{"Idempotency-Key": "k-1"})
    r1 = mw.send([aid], headers=h)
    r2 = mw.send([aid], headers=h)
    assert r1.status_code == 202 and r2.status_code == 200 and r1.json == r2.json
    assert len(mw.ns.repos.attachments.for_job(r1.json["jobs"][0]["id"])) == 1
    r3 = mw.send([aid])                                     # without the key the id is already used
    assert r3.status_code == 422 and r3.json["error"] == "unknown_attachment"


def test_partial_idempotent_replay_copies_for_the_missing_recipient(mw):
    aid = mw.staged()
    h = dict(mw.csrf, **{"Idempotency-Key": "k-2"})
    first = mw.send([aid], to=[PEER], headers=h)
    assert first.status_code == 202
    jid = first.json["jobs"][0]["id"]
    # the same key for two recipients is a different request ("k-2#0", "k-2#1"); a replay of k-2#0 + a new k-2#1
    mw.ns.repos.jobs.get(jid)
    from smsgw.db.repos import Job
    import dataclasses
    with mw.ns.engine.begin() as c:
        from sqlalchemy import update
        from smsgw.db import schema as s
        c.execute(update(s.jobs).where(s.jobs.c.id == jid).values(idempotency_key="k-3#0"))
    r = mw.send([aid], to=[PEER, "+61433333333"], headers=dict(mw.csrf, **{"Idempotency-Key": "k-3"}))
    assert r.status_code == 202 and r.json["jobs"][0]["id"] == jid
    other = r.json["jobs"][1]["id"]
    rows = mw.ns.repos.attachments.for_job(other)
    assert len(rows) == 1 and rows[0].blob_id == mw.ns.repos.attachments.get(aid).blob_id


def test_expired_upload_cannot_be_sent(mw):
    aid = mw.staged()
    mw.clock.t += 86401
    assert mw.send([aid]).json["error"] == "unknown_attachment"


def test_other_accounts_upload_cannot_be_sent(mw):
    bob_cl, bob_csrf, bob_dev = mw.other_user("bob")
    mw.enable(bob_dev)
    r = mw.upload(client=bob_cl, headers=bob_csrf)
    r = mw.send([r.json["id"]])
    assert r.status_code == 422 and r.json["error"] == "unknown_attachment"


def test_hourly_mms_rate_limit(mw):
    for i in range(30):
        if i % 25 == 0:
            mw.clock.t += 61                                   # stay under the 30/min upload limit
        assert mw.send([mw.staged(b"x", "text/plain", None)], text="").status_code == 202, i
    r = mw.send([mw.staged(b"y", "text/plain", None)], text="")
    assert r.status_code == 429 and r.json["error"] == "rate_limited"
    mw.clock.t += 3601
    assert mw.send([mw.staged(b"z", "text/plain", None)], text="").status_code == 202


def test_device_download_only_for_the_leasing_device_during_the_lease(mw):
    aid = mw.staged()
    jid = mw.send([aid]).json["jobs"][0]["id"]
    path = f"/api/v1/device/jobs/{jid}/attachments/{aid}"
    assert mw.dget(path).json["error"] == "lease_expired"                  # still queued: not leased
    tab = mw.more_device("Tablet")
    mw.enable(tab)
    mw.pull()
    r = mw.dget(path)
    assert r.status_code == 200 and r.data == JPEG and sha(r.data) == sha(JPEG)
    r = mw.dget(path, dev=tab)
    assert r.status_code == 403 and r.json["error"] == "not_leasing_device" and JPEG[20:60] not in r.data
    bob_cl, bob_csrf, bob_dev = mw.other_user("bob")
    r = mw.dget(path, dev=bob_dev)
    assert r.status_code == 404 and JPEG[20:60] not in r.data
    other = mw.staged(PNG, "image/png")
    assert mw.dget(f"/api/v1/device/jobs/{jid}/attachments/{other}").status_code == 404
    mw.clock.t += 601
    assert mw.dget(path).json["error"] == "lease_expired"


def test_device_download_needs_a_valid_signature(mw):
    aid = mw.staged()
    jid = mw.send([aid]).json["jobs"][0]["id"]
    mw.pull()
    path = f"/api/v1/device/jobs/{jid}/attachments/{aid}"
    h = mw.dev.headers("GET", path)
    h["X-Device-Signature"] = mw.dev.key.sign(b"something else")
    r = mw.dev.c.get(path, headers=h)
    assert r.status_code == 401 and JPEG[20:60] not in r.data


def test_report_stores_only_a_blind_index_and_matches_the_sent_copy(mw):
    aid = mw.staged()
    jid = mw.send([aid], text="caption").json["jobs"][0]["id"]
    mw.pull()
    r = mw.dev.post(f"/api/v1/device/jobs/{jid}/report",
                    {"state": "sent", "mms_message_id": "<mid-1@mmsc.example>"})
    assert r.status_code == 200 and r.json["state"] == "sent"
    j = mw.ns.repos.jobs.get(jid)
    assert j.mms_message_id_blind and "mid-1" not in j.mms_message_id_blind
    # the phone's history uploader then sees our own MMS in the Sent box: matched by Message-ID, not stored
    r = mw.inbound([mms_item("sent-copy", direction="out", body="caption", mms_message_id="<mid-1@mmsc.example>")])
    assert r.status_code == 200
    assert r.json["matched"] == 1 and r.json["stored"] == 0 and r.json["parts_needed"] == {"sent-copy": []}
    assert mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "sent-copy") is None
    assert mw.ns.repos.jobs.get(jid).matched_device_msg_id == "sent-copy"
    r = mw.inbound([mms_item("sent-copy", direction="out", body="caption", mms_message_id="<mid-1@mmsc.example>")])
    assert r.json["matched"] == 1


def test_report_reason_codes_and_bad_message_id(mw):
    jid = mw.send([mw.staged()]).json["jobs"][0]["id"]
    mw.pull()
    r = mw.dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "failed", "mms_message_id": "x" * 129})
    assert r.status_code == 422 and r.json["error"] == "bad_mms_message_id"
    r = mw.dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "failed", "reason": "mms_error_data_disabled"})
    assert r.status_code == 200
    assert mw.ns.repos.jobs.get(jid).failure_reason == "mms_error_data_disabled"


def test_thread_lists_the_mms_job_with_attachment_metadata(mw):
    aid = mw.staged(JPEG, "image/jpeg", "beach.jpg")
    mw.upload(JPEG[:500], "image/jpeg", None, thumb_of=aid)
    jid = mw.send([aid], text="caption", subject="Sun").json["jobs"][0]["id"]
    msgs = mw.client.get(f"/api/v1/messages?conversation={PEER.replace('+', '%2B')}", headers=mw.csrf).json["messages"]
    e = next(m for m in msgs if m["id"] == jid)
    assert e["kind"] == "mms" and e["subject"] == "Sun" and e["body"] == "caption"
    assert e["attachments"] == [{"id": aid, "content_type": "image/jpeg", "size": len(JPEG), "name": "beach.jpg",
                                 "state": "ready", "has_thumb": True}]
    assert "participants" not in e


def test_webhook_carries_metadata_and_a_url_never_content(mw):
    r = mw.client.post("/api/v1/webhooks", headers=mw.csrf,
                       json={"url": "https://hooks.example.com/x", "events": ["message.sent"]})
    assert r.status_code == 201
    aid = mw.staged(JPEG, "image/jpeg", "a.jpg")
    jid = mw.send([aid], text="t", subject="S").json["jobs"][0]["id"]
    mw.pull()
    mw.dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "sent"})
    d = mw.ns.repos.webhooks.list_deliveries(r.json["id"])[0]
    body = json.loads(mw.ns.services.crypto.decrypt(d.payload_enc, d.id.encode()))
    m = body["message"]
    assert m["kind"] == "mms" and m["subject"] == "S"
    assert m["attachments"] == [{"id": aid, "content_type": "image/jpeg", "size": len(JPEG), "name": "a.jpg",
                                 "state": "ready", "url": f"https://sms.example.com/api/v1/attachments/{aid}"}]
    assert base64.b64encode(JPEG).decode()[:40] not in json.dumps(body)


def test_webhook_template_attachment_count(mw):
    r = mw.client.post("/api/v1/webhooks", headers=mw.csrf,
                       json={"url": "https://hooks.example.com/x", "events": ["message.sent"],
                             "template": '{"n": "{{attachment_count}}", "t": "{{text}}"}'})
    assert r.status_code == 201, r.json
    jid = mw.send([mw.staged(), mw.staged(PNG, "image/png")], text="two").json["jobs"][0]["id"]
    mw.pull()
    mw.dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "sent"})
    d = mw.ns.repos.webhooks.list_deliveries(r.json["id"])[0]
    assert json.loads(mw.ns.services.crypto.decrypt(d.payload_enc, d.id.encode())) == {"n": "2", "t": "two"}


def test_devices_view_shows_caps_and_limits(mw):
    d = mw.client.get("/api/v1/devices", headers=mw.csrf).json["devices"][0]
    assert d["caps"] == ["mms_recv", "mms_send"] and d["sims"][0]["mms_max_bytes"] == LIMIT
    r = mw.dev.post("/api/v1/device/heartbeat", {"battery": 50})                 # caps absent: unchanged
    assert mw.client.get("/api/v1/devices", headers=mw.csrf).json["devices"][0]["caps"] == ["mms_recv", "mms_send"]
    r = mw.dev.post("/api/v1/device/heartbeat", {"caps": ["mms_recv", "weird"]})
    assert mw.client.get("/api/v1/devices", headers=mw.csrf).json["devices"][0]["caps"] == ["mms_recv"]
    assert mw.dev.post("/api/v1/device/heartbeat", {"caps": "mms_send"}).status_code == 400
    assert mw.dev.post("/api/v1/device/heartbeat", {"sims": [{"subscription_id": 1, "mms_max_bytes": -1}]}).status_code == 400


def test_register_accepts_caps_and_limits(mw):
    r = mw.client.post("/api/v1/devices/pair", headers=mw.csrf)
    from e2e_helpers import DeviceClient
    dc = DeviceClient(mw.app.test_client(), mw.clock)
    tok = json.loads(r.json["payload_json"])["token"]
    fcm = "fcm-new".ljust(20, "0")
    body = {"token": tok, "fcm_token": fcm, "name": "New", "device_pubkey": dc.key.pem(),
            "signature": dc.key.sign(f"{fcm}|{tok}".encode()), "caps": ["mms_recv", "mms_send"],
            "sims": [{"subscription_id": 2, "number": "", "label": "S", "mms_max_bytes": 1048576}]}
    r = dc.c.post("/api/v1/device/register", json=body)
    assert r.status_code == 201, r.json
    d = mw.ns.repos.devices.get(r.json["device_id"])
    assert json.loads(d.caps) == ["mms_recv", "mms_send"]
    assert mw.ns.repos.devices.list_sims(d.id)[0].mms_max_bytes == 1048576
