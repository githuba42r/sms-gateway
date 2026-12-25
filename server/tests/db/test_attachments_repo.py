"""MMS S1 repositories (migration 0015): attachment rows, the DB blob store, cascades and orphan cleanup.
Runs on SQLite by default and on PostgreSQL / MariaDB when TEST_DATABASE_URL is set (LONGBLOB on MySQL: > 64 KiB)."""
import pytest

from smsgw.db.repos import Attachment, AttachmentGone, Conflict, Device, Job, Message

NOW = 1000


def att(aid, account, *, blob="b1", state="staged", job=None, msg=None, dev=None, role="content", thumb_of=None,
        ordinal=0, expires=NOW + 100, size=10):
    return Attachment(id=aid, account_id=account.id, content_type="image/jpeg", size=size, state=state, created_ts=NOW,
                      job_id=job, message_id=msg, device_id=dev, role=role, thumb_of=thumb_of, ordinal=ordinal,
                      blob_id=blob, expires_ts=expires if state == "staged" else None)


def job(account, device, jid="j1", key=None, kind="mms", state="queued"):
    return Job(id=jid, account_id=account.id, device_id=device.id, to_enc=b"t", to_blind="tb", text_enc=b"x",
               state=state, created_ts=NOW, updated_ts=NOW, idempotency_key=key, kind=kind)


def msg(account, device, mid="m1", dmid="d1", pending=1):
    return Message(id=mid, account_id=account.id, device_id=device.id, device_msg_id=dmid, direction="in",
                   address_enc=b"a", address_blind="ab", body_enc=b"b", ts_ms=5, kind="mms", parts_pending=pending)


@pytest.fixture
def dev(repos, account):
    return repos.devices.create(Device(id="dev1", account_id=account.id, name="P", status="active", created_ts=1))


def test_large_blob_roundtrip_and_quota(repos, account):
    big = bytes(range(256)) * 1200                                   # 300 KiB: above MySQL BLOB's 64 KiB
    assert repos.attachments.stage(att("a1", account), big, 10 ** 6, NOW)
    assert repos.blobs.get("b1") == big
    assert repos.blobs.used_bytes(account.id) == len(big) and repos.blobs.total_bytes() == len(big)
    assert not repos.attachments.stage(att("a2", account, blob="b2"), big * 3, 10 ** 6, NOW)     # over quota
    assert repos.attachments.get("a2") is None and repos.blobs.get("b2") is None


def test_delete_staged_in_use_and_not_found(repos, account, dev):
    repos.attachments.stage(att("a1", account), b"x", 10 ** 6, NOW)
    repos.attachments.stage(att("t1", account, blob="bt", role="thumb", thumb_of="a1"), b"t", 10 ** 6, NOW)
    other = repos.accounts.create("eve", status="active", now=1)
    assert repos.attachments.delete_staged(other.id, "a1") == "not_found"
    assert repos.attachments.delete_staged(account.id, "a1") == "deleted"
    assert repos.attachments.get("t1") is None and repos.blobs.get("b1") is None and repos.blobs.get("bt") is None
    repos.attachments.stage(att("a2", account, blob="b2"), b"x", 10 ** 6, NOW)
    assert repos.attachments.create_job(job(account, dev), ["a2"], (), NOW)
    assert repos.attachments.delete_staged(account.id, "a2") == "in_use"


def test_create_job_consumes_once_and_copies_share_the_blob(repos, account, dev):
    repos.attachments.stage(att("a1", account), b"x", 10 ** 6, NOW)
    repos.attachments.stage(att("a2", account, blob="b2"), b"y", 10 ** 6, NOW)
    assert repos.attachments.create_job(job(account, dev, "j1"), ["a2", "a1"], (), NOW)
    rows = repos.attachments.for_job("j1")
    assert [(r.id, r.ordinal, r.state, r.device_id) for r in rows] == [("a2", 0, "ready", "dev1"), ("a1", 1, "ready", "dev1")]
    with pytest.raises(AttachmentGone):                                # already taken: nothing is written
        repos.attachments.create_job(job(account, dev, "j2"), ["a1"], (), NOW)
    assert repos.jobs.get("j2") is None
    copy = att("c1", account, blob="b1", state="ready", job="j3", dev="dev1")
    assert repos.attachments.create_job(job(account, dev, "j3"), (), [copy], NOW)
    assert repos.attachments.get("c1").blob_id == "b1"


def test_create_job_refuses_inactive_device_expired_upload_and_idempotency_clash(repos, account, dev):
    repos.attachments.stage(att("a1", account, expires=NOW - 1), b"x", 10 ** 6, NOW)
    with pytest.raises(AttachmentGone):
        repos.attachments.create_job(job(account, dev, "j1"), ["a1"], (), NOW)
    repos.attachments.stage(att("a2", account, blob="b2"), b"x", 10 ** 6, NOW)
    assert repos.attachments.create_job(job(account, dev, "j2", key="k"), ["a2"], (), NOW)
    repos.attachments.stage(att("a3", account, blob="b3"), b"x", 10 ** 6, NOW)
    with pytest.raises(Conflict):
        repos.attachments.create_job(job(account, dev, "j3", key="k"), ["a3"], (), NOW)
    assert repos.attachments.get("a3").state == "staged"
    repos.devices.update_status("dev1", "blocked")
    assert repos.attachments.create_job(job(account, dev, "j4"), ["a3"], (), NOW) is False
    assert repos.attachments.get("a3").state == "staged"


def test_insert_mms_message_duplicate_and_store_part(repos, account, dev):
    m = msg(account, dev, pending=2)
    rows = [att("p0", account, blob=None, state="pending", msg="m1", dev="dev1", ordinal=0),
            att("p1", account, blob=None, state="pending", msg="m1", dev="dev1", ordinal=1)]
    assert repos.attachments.insert_mms_message(m, rows)
    assert repos.attachments.insert_mms_message(msg(account, dev, mid="m2"), []) is False      # same device_msg_id
    assert repos.attachments.by_ordinal("m1", 1).id == "p1"
    assert repos.attachments.store_part("p0", "bp0", account.id, b"ct", "image/jpeg", b"d", NOW, 10 ** 6) == ("stored", 1)
    assert repos.attachments.store_part("p0", "bpx", account.id, b"ct", "image/jpeg", b"d", NOW, 10 ** 6) == ("duplicate", 0)
    assert repos.attachments.store_part("p1", "bp1", account.id, b"x" * 50, "image/jpeg", b"d", NOW, 10) == ("quota", 0)
    assert repos.attachments.get("p1").state == "missing" and repos.blobs.get("bp1") is None
    # Task 71 (L5): a missing part is final, even once space is free again
    assert repos.attachments.store_part("p1", "bp1", account.id, b"ok", "image/png", b"d", NOW, 10 ** 6) == \
        ("not_requested", None)
    assert repos.attachments.get("p1").state == "missing" and repos.blobs.get("bp1") is None
    assert repos.attachments.store_part("nope", "b", account.id, b"x", "x", b"d", NOW, 10) == ("gone", 0)


def test_mark_missing(repos, account, dev):
    repos.attachments.insert_mms_message(msg(account, dev), [att("p0", account, blob=None, state="pending", msg="m1",
                                                                  dev="dev1")])
    assert repos.attachments.mark_missing("p0") == 0
    assert repos.attachments.mark_missing("p0") is None
    assert repos.messages.get("m1").parts_pending == 0


def test_message_delete_removes_parts_and_unshared_blobs(repos, account, dev):
    repos.attachments.insert_mms_message(msg(account, dev), [att("p0", account, blob=None, state="pending", msg="m1",
                                                                  dev="dev1")])
    repos.attachments.store_part("p0", "bp0", account.id, b"ct", "image/jpeg", b"d", NOW, 10 ** 6)
    assert repos.messages.delete_message(account.id, "m1", NOW) is not None
    assert repos.attachments.get("p0") is None and repos.blobs.get("bp0") is None
    assert repos.messages.is_tombstoned("dev1", "d1")


def test_job_delete_keeps_a_blob_another_job_still_uses(repos, account, dev):
    repos.attachments.stage(att("a1", account), b"x", 10 ** 6, NOW)
    repos.attachments.create_job(job(account, dev, "j1", state="queued"), ["a1"], (), NOW)
    repos.attachments.create_job(job(account, dev, "j2"), (), [att("c2", account, state="ready", job="j2", dev="dev1")], NOW)
    repos.jobs.set_state("j1", "sent", NOW)
    repos.jobs.set_state("j2", "sent", NOW)
    repos.attachments.set_job_mms_id("j1", "blindX")
    assert repos.messages.delete_job(account.id, "j1", "bb", (), NOW)[0] == "deleted"
    assert repos.attachments.get("a1") is None and repos.blobs.get("b1") is not None        # j2 still uses it
    assert repos.attachments.mms_tombstoned("dev1", "blindX")
    assert repos.messages.delete_job(account.id, "j2", "bb", (), NOW)[0] == "deleted"
    assert repos.blobs.get("b1") is None and repos.blobs.count() == 0


def test_device_delete_removes_its_attachments_and_blobs_in_one_go(repos, account, dev):
    repos.attachments.insert_mms_message(msg(account, dev), [att("p0", account, blob=None, state="pending", msg="m1",
                                                                  dev="dev1")])
    repos.attachments.store_part("p0", "bp0", account.id, b"ct", "image/jpeg", b"d", NOW, 10 ** 6)
    repos.attachments.stage(att("a1", account), b"x", 10 ** 6, NOW)
    repos.attachments.create_job(job(account, dev, "j1"), ["a1"], (), NOW)
    repos.attachments.stage(att("s1", account, blob="bs"), b"x", 10 ** 6, NOW)          # staged: not the device's
    repos.devices.delete("dev1")
    assert repos.attachments.count(account.id) == 1 and repos.blobs.count(account.id) == 1
    assert repos.blobs.get("bs") is not None


def test_account_delete_cascades_rows_and_blobs(repos, account, dev):
    repos.attachments.stage(att("a1", account), b"x", 10 ** 6, NOW)
    repos.attachments.create_job(job(account, dev, "j1"), ["a1"], (), NOW)
    repos.attachments.stage(att("s1", account, blob="bs"), b"x", 10 ** 6, NOW)
    assert repos.accounts.delete(account.id)
    assert repos.attachments.count() == 0 and repos.blobs.count() == 0


def test_purge_expired_staged_and_orphans(repos, account, dev):
    repos.attachments.stage(att("old", account, expires=NOW - 1), b"x", 10 ** 6, NOW)
    repos.attachments.stage(att("new", account, blob="b2"), b"x", 10 ** 6, NOW)
    repos.blobs.put("orphan", account.id, b"zz", NOW)
    assert repos.attachments.purge_expired_staged(NOW) == 1
    assert repos.attachments.get("old") is None and repos.blobs.get("b1") is None
    assert repos.blobs.delete_orphans(account.id) == 1 and repos.blobs.get("orphan") is None
    assert repos.attachments.get("new") is not None and repos.blobs.get("b2") is not None


def test_lease_next_skips_mms_for_a_device_without_the_cap(repos, account, dev):
    repos.jobs.create(job(account, dev, "jm", kind="mms"))
    repos.jobs.create(Job(id="js", account_id=account.id, device_id="dev1", to_enc=b"t", to_blind="tb", text_enc=b"x",
                          state="queued", created_ts=NOW + 1, updated_ts=NOW + 1))
    got = repos.jobs.lease_next("dev1", NOW, 120, allow_mms=False, mms_lease_s=600)
    assert got.id == "js" and got.lease_expires_ts == NOW + 120
    assert repos.jobs.lease_next("dev1", NOW, 120, allow_mms=False, mms_lease_s=600) is None
    got = repos.jobs.lease_next("dev1", NOW, 120, allow_mms=True, mms_lease_s=600)
    assert got.id == "jm" and got.lease_expires_ts == NOW + 600


def test_job_by_mms_id(repos, account, dev):
    repos.jobs.create(job(account, dev, "jm"))
    repos.attachments.set_job_mms_id("jm", "blind1")
    assert repos.attachments.job_by_mms_id("dev1", "blind1").id == "jm"
    assert repos.attachments.job_by_mms_id("dev1", "other") is None
