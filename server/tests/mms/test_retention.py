"""MMS S5: attachments follow the text's retention (message delete, device removal, account deletion), staged TTL sweep,
and administrators never see attachment content, names or types."""
import json

from mms.conftest import JPEG, PEER, mms_item

PATH = "/api/v1/device/messages/{}/parts/{}"


def _received(w, dmid="m1"):
    w.inbound([mms_item(dmid)])
    assert w.dput(PATH.format(dmid, 0), JPEG).json == {"stored": True}
    return w.ns.repos.messages.get_by_device_msg(w.dev.device_id, dmid)


def test_deleting_a_received_mms_deletes_its_bytes(mw):
    m = _received(mw)
    assert mw.ns.repos.blobs.count() == 1
    assert mw.client.delete(f"/api/v1/messages/{m.id}", headers=mw.csrf, json={"confirm": "delete"}).status_code == 200
    assert mw.ns.repos.blobs.count() == 0 and mw.ns.repos.attachments.count() == 0


def test_device_removal_purges_its_attachments(mw):
    _received(mw)
    jid = mw.send([mw.staged()]).json["jobs"][0]["id"]
    keep = mw.staged()                                              # a staged upload is the account's, not the phone's
    assert mw.ns.repos.blobs.count() == 3
    r = mw.client.delete(f"/api/v1/devices/{mw.dev.device_id}", headers=mw.csrf, json={"confirm": "remove"})
    assert r.status_code == 200
    assert mw.ns.repos.jobs.get(jid) is None
    assert mw.ns.repos.blobs.count() == 1 and mw.ns.repos.attachments.get(keep) is not None


def test_admin_removing_a_device_purges_too(mw):
    _received(mw)
    r = mw.admin.delete(f"/api/v1/admin/devices/{mw.dev.device_id}", headers=mw.acsrf, json={"confirm": "Pixel"})
    assert r.status_code == 200, r.json
    assert mw.ns.repos.blobs.count() == 0


def test_account_deletion_purges_everything(mw):
    _received(mw)
    mw.staged()
    r = mw.admin.delete(f"/api/v1/admin/users/{mw.acct.id}", headers=mw.acsrf, json={"confirm": "alice"})
    assert r.status_code == 200, r.json
    assert mw.ns.repos.blobs.count() == 0 and mw.ns.repos.attachments.count() == 0


def test_scheduler_sweeps_expired_uploads_and_orphans(mw):
    old = mw.staged()
    mw.clock.t += 86400 + 5
    fresh = mw.staged()
    mw.ns.repos.blobs.put("orphanblob", mw.acct.id, b"x", int(mw.clock.t))
    sched = mw.app.extensions["scheduler"]
    assert sched.tick()
    assert mw.ns.repos.attachments.get(old) is None and mw.ns.repos.attachments.get(fresh) is not None
    assert mw.ns.repos.blobs.get("orphanblob") is None and mw.ns.repos.blobs.count() == 1


def test_admin_api_never_shows_attachment_content_names_or_types(mw):
    _received(mw)
    mw.staged(JPEG, "image/jpeg", "PrivateHoliday.jpg")
    seen = ""
    for p in ("/api/v1/admin/overview", "/api/v1/admin/users", f"/api/v1/admin/users/{mw.acct.id}", "/api/v1/admin/audit"):
        r = mw.admin.get(p, headers=mw.acsrf)
        assert r.status_code == 200, p
        seen += r.get_data(as_text=True)
    assert "PrivateHoliday" not in seen and "image/jpeg" not in seen and "IMG_1" not in seen
    assert isinstance(mw.admin.get("/api/v1/admin/overview", headers=mw.acsrf).json["attachment_bytes"], int)
    aid = mw.staged()
    assert mw.admin.get(f"/api/v1/attachments/{aid}", headers=mw.acsrf).status_code == 403


def test_message_list_never_carries_bytes(mw):
    _received(mw)
    text = mw.client.get("/api/v1/messages", headers=mw.csrf).get_data(as_text=True)
    import base64
    assert base64.b64encode(JPEG[:30]).decode()[:20] not in text and "\\u00ff\\u00d8" not in text
    assert json.loads(text)["messages"][0]["attachments"][0]["state"] == "ready"
