"""MMS attachment rows and the DB blob store (migration 0015). Named operations only; bytes are ciphertext here.

A blob is deleted when no ``attachments`` row references it any more: in the same transaction by every delete path that
removes attachment rows (``drop_unreferenced_blobs``), and by ``delete_orphans`` (scheduler backstop, device removal).
"""
from __future__ import annotations

from typing import Optional, Sequence

from sqlalchemy import and_, delete, exists, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import schema as s
from .repos import Attachment, AttachmentGone, Conflict, Job, Message
from .sql_common import Base, to_entity, to_values

a = s.attachments
bl = s.attachment_blobs


def drop_unreferenced_blobs(c, blob_ids: Sequence[Optional[str]]) -> int:
    """Inside an open transaction ``c``: deletes those of ``blob_ids`` that no attachment row references any more."""
    ids = sorted({b for b in blob_ids if b})
    if not ids:
        return 0
    still = {r[0] for r in c.execute(select(a.c.blob_id).where(a.c.blob_id.in_(ids)).distinct())}
    gone = [b for b in ids if b not in still]
    if not gone:
        return 0
    return c.execute(delete(bl).where(bl.c.blob_id.in_(gone))).rowcount


def blob_ids_where(c, *conds) -> list[str]:
    return [r[0] for r in c.execute(select(a.c.blob_id).where(a.c.blob_id.is_not(None), *conds).distinct())]


class SqlBlobStore(Base):
    def put(self, blob_id, account_id, data, now):
        self._exec(insert(bl).values(blob_id=blob_id, account_id=account_id, data=data, size=len(data), created_ts=now))

    def get(self, blob_id):
        with self.engine.connect() as c:
            return c.execute(select(bl.c.data).where(bl.c.blob_id == blob_id)).scalar_one_or_none()

    def delete(self, blob_ids):
        with self.engine.begin() as c:
            return drop_unreferenced_blobs(c, blob_ids)

    def delete_orphans(self, account_id=None):
        ref = exists().where(a.c.blob_id == bl.c.blob_id)
        stmt = delete(bl).where(~ref)
        if account_id is not None:
            stmt = stmt.where(bl.c.account_id == account_id)
        return self._exec(stmt)

    def used_bytes(self, account_id):
        with self.engine.connect() as c:
            return int(c.execute(select(func.coalesce(func.sum(bl.c.size), 0))
                                 .where(bl.c.account_id == account_id)).scalar_one())

    def total_bytes(self):
        with self.engine.connect() as c:
            return int(c.execute(select(func.coalesce(func.sum(bl.c.size), 0))).scalar_one())

    def count(self, account_id=None):
        stmt = select(func.count()).select_from(bl)
        if account_id is not None:
            stmt = stmt.where(bl.c.account_id == account_id)
        with self.engine.connect() as c:
            return int(c.execute(stmt).scalar_one())


def _lock_quota(c, account_id) -> None:
    """Task 71: serialises the quota check of one account. The no-op UPDATE takes the account row's write lock
    (PostgreSQL / MariaDB) or the database write lock (SQLite) BEFORE the used-bytes sum is read, so two concurrent
    uploads cannot both pass the check on the same total (each one overshot the quota by up to one body before)."""
    ac = s.accounts
    c.execute(update(ac).where(ac.c.id == account_id).values(created_ts=ac.c.created_ts))


def _used(c, account_id) -> int:
    return int(c.execute(select(func.coalesce(func.sum(bl.c.size), 0)).where(bl.c.account_id == account_id)).scalar_one())


class SqlAttachmentRepo(Base):
    # ---- reads ----
    def get(self, attachment_id):
        return self._one(Attachment, select(a).where(a.c.id == attachment_id))

    def thumb_for(self, attachment_id):
        return self._one(Attachment, select(a).where(a.c.thumb_of == attachment_id, a.c.role == "thumb",
                                                     a.c.state.in_(("ready", "staged"))).order_by(a.c.id).limit(1))

    def for_entries(self, *, message_ids=(), job_ids=()):
        conds = []
        if message_ids:
            conds.append(a.c.message_id.in_(list(message_ids)))
        if job_ids:
            conds.append(a.c.job_id.in_(list(job_ids)))
        if not conds:
            return []
        return self._all(Attachment, select(a).where(or_(*conds)).order_by(a.c.ordinal, a.c.role, a.c.created_ts, a.c.id))

    def for_message(self, message_id):
        return self._all(Attachment, select(a).where(a.c.message_id == message_id).order_by(a.c.ordinal, a.c.role, a.c.id))

    def for_job(self, job_id):
        return self._all(Attachment, select(a).where(a.c.job_id == job_id).order_by(a.c.ordinal, a.c.role, a.c.id))

    def by_ordinal(self, message_id, ordinal):
        return self._one(Attachment, select(a).where(a.c.message_id == message_id, a.c.ordinal == ordinal))

    def count(self, account_id=None):
        stmt = select(func.count()).select_from(a)
        if account_id is not None:
            stmt = stmt.where(a.c.account_id == account_id)
        with self.engine.connect() as c:
            return int(c.execute(stmt).scalar_one())

    # ---- staged web uploads ----
    def stage(self, row: Attachment, data: bytes, quota: int, now: int) -> bool:
        """Stores the ciphertext ``data`` and the staged row in ONE transaction; False (nothing written) when the
        account's stored ciphertext would exceed ``quota``."""
        with self.engine.begin() as c:
            _lock_quota(c, row.account_id)
            if _used(c, row.account_id) + len(data) > quota:
                return False
            c.execute(insert(bl).values(blob_id=row.blob_id, account_id=row.account_id, data=data, size=len(data),
                                        created_ts=now))
            c.execute(insert(a).values(**to_values(row, a)))
            return True

    def delete_staged(self, account_id, attachment_id):
        """The chip's "x": deletes a staged upload (and its thumbnail) and the blob it alone used.
        Returns deleted | not_found | in_use (the row already belongs to a job or message)."""
        with self.engine.begin() as c:
            row = c.execute(select(a).where(a.c.id == attachment_id, a.c.account_id == account_id)).first()
            if row is None:
                return "not_found"
            if row.job_id is not None or row.message_id is not None or row.state != "staged":
                return "in_use"
            ids = [attachment_id] + [r[0] for r in c.execute(select(a.c.id).where(
                a.c.thumb_of == attachment_id, a.c.account_id == account_id, a.c.state == "staged",
                a.c.job_id.is_(None), a.c.message_id.is_(None)))]
            blobs = blob_ids_where(c, a.c.id.in_(ids))
            c.execute(delete(a).where(a.c.id.in_(ids), a.c.state == "staged"))
            drop_unreferenced_blobs(c, blobs)
            return "deleted"

    def purge_expired_staged(self, now):
        """Staged uploads never sent before their expiry are deleted with their blobs; then orphans are swept."""
        with self.engine.begin() as c:
            cond = and_(a.c.state == "staged", a.c.job_id.is_(None), a.c.message_id.is_(None),
                        a.c.expires_ts.is_not(None), a.c.expires_ts < now)
            blobs = blob_ids_where(c, cond)
            n = c.execute(delete(a).where(cond)).rowcount
            drop_unreferenced_blobs(c, blobs)
        return n

    # ---- MMS jobs ----
    def create_job(self, job: Job, consume: Sequence[str], copies: Sequence[Attachment], now: int) -> bool:
        """The MMS twin of ``JobRepo.create_if_device_active``: ONE transaction that takes the device's row lock, inserts
        the job, then either takes over the staged uploads ``consume`` (content ids; their staged thumbnails follow) or
        inserts ``copies`` (rows prepared by the service, sharing the blobs). False = device not active. Raises Conflict
        (idempotency key) or AttachmentGone (a staged upload was sent/deleted/expired meanwhile): nothing is written."""
        return self.create_jobs([(job, consume, copies)], now)

    def create_jobs(self, items: Sequence[tuple], now: int) -> bool:
        """Task 71: several MMS jobs of ONE device ((job, consume, copies) each, as ``create_job``) in ONE transaction:
        the multi-recipient send is all or nothing."""
        d, j = s.devices, s.jobs
        items = list(items)
        if not items:
            return True
        if len({it[0].device_id for it in items}) != 1:
            raise ValueError("create_jobs: jobs of one device only")
        try:
            with self.engine.begin() as c:
                if not c.execute(update(d).where(d.c.id == items[0][0].device_id, d.c.status == "active")
                                 .values(status=d.c.status)).rowcount:
                    return False
                for job, consume, copies in items:
                    self._insert_job(c, job, consume, copies, now)
                return True
        except IntegrityError as e:
            with self.engine.connect() as c:
                for job, _, _ in items:
                    clash = j.c.id == job.id
                    if job.idempotency_key is not None:
                        clash = clash | ((j.c.account_id == job.account_id) & (j.c.idempotency_key == job.idempotency_key))
                    if c.execute(select(j.c.id).where(clash)).first() is not None:
                        raise Conflict(str(e.orig)) from e
            raise

    @staticmethod
    def _insert_job(c, job: Job, consume: Sequence[str], copies: Sequence[Attachment], now: int) -> None:
        j = s.jobs
        c.execute(insert(j).values(**to_values(job, j)))
        if consume:
            staged = and_(a.c.account_id == job.account_id, a.c.state == "staged", a.c.job_id.is_(None),
                          a.c.message_id.is_(None), or_(a.c.expires_ts.is_(None), a.c.expires_ts >= now))
            for i, aid in enumerate(consume):           # ordinal = the order the user chose
                if c.execute(update(a).where(a.c.id == aid, a.c.role == "content", staged)
                             .values(job_id=job.id, device_id=job.device_id, state="ready", expires_ts=None,
                                     ordinal=i)).rowcount != 1:
                    raise AttachmentGone()
                c.execute(update(a).where(a.c.thumb_of == aid, a.c.role == "thumb", staged)
                          .values(job_id=job.id, device_id=job.device_id, state="ready", expires_ts=None,
                                  ordinal=i))
        for row in copies:
            c.execute(insert(a).values(**to_values(row, a)))

    def job_by_mms_id(self, device_id, blind):
        j = s.jobs
        return self._one(Job, select(j).where(j.c.device_id == device_id, j.c.mms_message_id_blind == blind)
                         .order_by(j.c.created_ts, j.c.id).limit(1))

    def set_job_mms_id(self, job_id, blind):
        j = s.jobs
        self._exec(update(j).where(j.c.id == job_id, j.c.mms_message_id_blind.is_(None)).values(mms_message_id_blind=blind))

    def mms_tombstoned(self, device_id, blind):
        tb = s.message_tombstones
        with self.engine.connect() as c:
            return c.execute(select(tb.c.id).where(tb.c.device_id == device_id,
                                                   tb.c.mms_message_id_blind == blind)).first() is not None

    # ---- received MMS ----
    def insert_mms_message(self, message: Message, rows: Sequence[Attachment]) -> bool:
        """The message row and its pending part rows in ONE transaction; False when (device, device_msg_id) exists."""
        t = s.messages
        try:
            with self.engine.begin() as c:
                c.execute(insert(t).values(**to_values(message, t)))
                for r in rows:
                    c.execute(insert(a).values(**to_values(r, a)))
                return True
        except IntegrityError:
            with self.engine.connect() as c:
                if c.execute(select(t.c.id).where(t.c.device_id == message.device_id,
                                                  t.c.device_msg_id == message.device_msg_id)).first() is not None:
                    return False
            raise

    def _decrement(self, c, message_id) -> int:
        t = s.messages
        c.execute(update(t).where(t.c.id == message_id, t.c.parts_pending > 0)
                  .values(parts_pending=t.c.parts_pending - 1))
        return int(c.execute(select(t.c.parts_pending).where(t.c.id == message_id)).scalar_one_or_none() or 0)

    def store_part(self, attachment_id, blob_id, account_id, data, content_type, digest_enc, now, quota):
        """Stores one received part (ciphertext ``data``) and marks its row ready, ONE transaction.
        Returns (status, parts_pending): stored | duplicate (already stored) | not_requested (the row is ``missing``:
        nothing stored) | quota (refused; the pending row becomes missing) | gone (row deleted meanwhile)."""
        with self.engine.begin() as c:
            _lock_quota(c, account_id)
            row = c.execute(select(a).where(a.c.id == attachment_id)).first()
            if row is None:
                return "gone", 0
            if row.state == "missing":
                # Task 71 (L5): a part the server never requested (over MMS_MAX_PART_BYTES / MMS_MAX_MESSAGE_BYTES, MMS
                # off), refused for quota, or reported gone by the phone is final: storing it would bypass those caps
                return "not_requested", None
            if row.state != "pending":
                return "duplicate", 0
            if _used(c, account_id) + len(data) > quota:
                pend = None
                if c.execute(update(a).where(a.c.id == attachment_id, a.c.state == "pending")
                             .values(state="missing")).rowcount == 1:
                    pend = self._decrement(c, row.message_id)
                return "quota", pend
            c.execute(insert(bl).values(blob_id=blob_id, account_id=account_id, data=data, size=len(data),
                                        created_ts=now))
            if c.execute(update(a).where(a.c.id == attachment_id, a.c.state == "pending", a.c.blob_id.is_(None))
                         .values(state="ready", blob_id=blob_id, content_type=content_type,
                                 digest_enc=digest_enc)).rowcount != 1:
                raise AttachmentGone()
            return "stored", self._decrement(c, row.message_id)

    def mark_missing(self, attachment_id):
        """pending -> missing (the part is gone on the phone). Returns the message's parts still pending, None if the
        row was not pending."""
        with self.engine.begin() as c:
            row = c.execute(select(a).where(a.c.id == attachment_id)).first()
            if row is None or c.execute(update(a).where(a.c.id == attachment_id, a.c.state == "pending")
                                        .values(state="missing")).rowcount != 1:
                return None
            return self._decrement(c, row.message_id)

    def add(self, rows):
        with self.engine.begin() as c:
            for r in rows:
                c.execute(insert(a).values(**to_values(r, a)))
