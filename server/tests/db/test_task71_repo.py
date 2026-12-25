"""Task 71 repository changes (SQLite by default; PostgreSQL / MariaDB with TEST_DATABASE_URL): the session epoch
(migration 0017), all-or-nothing multi-recipient job writes (SMS and MMS), the serialised MMS quota, the set-once MMS
Message-ID and the compare-and-swap on a contact change result."""
import threading

import pytest
from sqlalchemy import inspect

from smsgw.db.repos import Attachment, Conflict, Device, Job

NOW = 1000


def _job(account, device, jid, key=None, kind="sms"):
    return Job(id=jid, account_id=account.id, device_id=device.id, to_enc=b"t", to_blind="tb", text_enc=b"x",
               state="queued", created_ts=NOW, updated_ts=NOW, idempotency_key=key, kind=kind)


@pytest.fixture
def active(repos, account):
    return repos.devices.create(Device(id="dev1", account_id=account.id, name="P", status="active", created_ts=1))


def test_migration_0017_adds_the_session_epoch(engine, repos, account):
    cols = {c["name"]: c for c in inspect(engine).get_columns("accounts")}
    assert "session_epoch" in cols and not cols["session_epoch"]["nullable"]
    assert repos.accounts.get(account.id).session_epoch == 0
    assert repos.accounts.bump_session_epoch(account.id) == 1
    assert repos.accounts.bump_session_epoch(account.id) == 2
    assert repos.accounts.get(account.id).session_epoch == 2


def test_multi_recipient_jobs_are_all_or_nothing(repos, account, active):
    repos.jobs.create_if_device_active(_job(account, active, "j0", key="k#1"))
    with pytest.raises(Conflict):
        repos.jobs.create_all_if_device_active([_job(account, active, "j1", key="k#0"),
                                                _job(account, active, "j2", key="k#1")])
    assert repos.jobs.get("j1") is None and repos.jobs.get("j2") is None          # the first one was rolled back
    assert repos.jobs.create_all_if_device_active([_job(account, active, "j3"), _job(account, active, "j4")])
    assert repos.jobs.get("j3") and repos.jobs.get("j4")
    repos.devices.update_status(active.id, "blocked")
    assert repos.jobs.create_all_if_device_active([_job(account, active, "j5"), _job(account, active, "j6")]) is False
    assert repos.jobs.get("j5") is None and repos.jobs.get("j6") is None


def _att(aid, account, blob, size=10):
    return Attachment(id=aid, account_id=account.id, content_type="image/jpeg", size=size, state="staged", created_ts=NOW,
                      role="content", ordinal=0, blob_id=blob, expires_ts=NOW + 100)


def test_mms_jobs_are_all_or_nothing(repos, account, active):
    assert repos.attachments.stage(_att("a1", account, "b1"), b"x" * 10, 10 ** 6, NOW)
    copy = Attachment(id="c2", account_id=account.id, content_type="image/jpeg", size=10, state="ready", created_ts=NOW,
                      job_id="m2", device_id=active.id, ordinal=0, blob_id="b1")
    repos.jobs.create_if_device_active(_job(account, active, "m0", key="k#1", kind="mms"))
    with pytest.raises(Conflict):
        repos.attachments.create_jobs([(_job(account, active, "m1", key="k#0", kind="mms"), ["a1"], ()),
                                       (_job(account, active, "m2", key="k#1", kind="mms"), (), [copy])], NOW)
    assert repos.jobs.get("m1") is None and repos.attachments.get("a1").state == "staged"   # nothing consumed
    assert repos.attachments.create_jobs([(_job(account, active, "m1", kind="mms"), ["a1"], ()),
                                          (_job(account, active, "m2", kind="mms"), (), [copy])], NOW)
    assert repos.attachments.get("a1").job_id == "m1" and repos.attachments.get("c2").job_id == "m2"


def test_mms_message_id_is_set_once(repos, account, active):
    repos.jobs.create_if_device_active(_job(account, active, "m1", kind="mms"))
    repos.attachments.set_job_mms_id("m1", "first")
    repos.attachments.set_job_mms_id("m1", "second")
    assert repos.jobs.get("m1").mms_message_id_blind == "first"


def test_concurrent_uploads_cannot_overshoot_the_quota(repos, account):
    """Each stage() takes the account lock before it sums the used bytes: of N concurrent uploads that each fit alone
    but not together, exactly as many as fit succeed."""
    n, size, quota = 6, 400, 1000                                   # two fit
    barrier = threading.Barrier(n)
    results = []

    def one(i):
        barrier.wait()
        try:
            results.append(repos.attachments.stage(_att(f"q{i}", account, f"qb{i}", size), b"y" * size, quota, NOW))
        except Exception as e:                                      # noqa: BLE001  (a lock timeout would be a failure)
            results.append(e)
    ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert all(isinstance(r, bool) for r in results), results
    assert results.count(True) == 2 and repos.blobs.used_bytes(account.id) == 2 * size


def test_contact_change_result_is_compare_and_swap(repos, account, active):
    from smsgw.db.repos import ContactChange
    repos.contact_book.add_change(ContactChange(
        id="ch1", account_id=account.id, device_id=active.id, web_contact_id=None, contact_key="k", op="delete",
        payload_enc=None, state="pending", reason=None, seq=0, offered_ts=None, created_ts=NOW, updated_ts=NOW))
    assert repos.contact_book.close_change_if_pending("ch1", state="applied", updated_ts=NOW + 1)
    assert not repos.contact_book.close_change_if_pending("ch1", state="failed", reason="x", updated_ts=NOW + 2)
    assert repos.contact_book.get_change(active.id, "ch1").state == "applied"
