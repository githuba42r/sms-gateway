"""Job repository. ``lease_next`` is atomic via a guarded UPDATE (portable on all backends)."""
from __future__ import annotations

from sqlalchemy import and_, func, insert, or_, select, tuple_, update
from sqlalchemy.exc import IntegrityError

from . import schema as s
from .repos import Conflict, Job
from .sql_common import Base, to_values

t = s.jobs


class SqlJobRepo(Base):
    def create(self, job: Job) -> Job:
        clash = t.c.id == job.id
        if job.idempotency_key is not None:
            clash = clash | ((t.c.account_id == job.account_id) & (t.c.idempotency_key == job.idempotency_key))
        self._insert(insert(t).values(**to_values(job, t)), select(t.c.id).where(clash))
        return job

    def create_if_device_active(self, job: Job) -> bool:
        """Task 39: inserts the job only while its device is ``active``; False (nothing written) otherwise. ONE
        transaction that starts with the no-op ``UPDATE devices SET status=status WHERE id AND status='active'``: it
        checks the status on the latest row version and takes that row's write lock (PostgreSQL / MariaDB) or the
        database write lock (SQLite) before the INSERT. A status change (``SqlDeviceRepo.transition``) holds the same
        lock while it fails the device's queued jobs, so either it sees this job and fails it, or this insert sees the
        new status and writes nothing. Conflict on (account, idempotency key) as ``create``."""
        d = s.devices
        clash = t.c.id == job.id
        if job.idempotency_key is not None:
            clash = clash | ((t.c.account_id == job.account_id) & (t.c.idempotency_key == job.idempotency_key))
        try:
            with self.engine.begin() as c:
                if not c.execute(update(d).where(d.c.id == job.device_id, d.c.status == "active")
                                 .values(status=d.c.status)).rowcount:
                    return False
                c.execute(insert(t).values(**to_values(job, t)))
                return True
        except IntegrityError as e:
            with self.engine.connect() as c:
                if c.execute(select(t.c.id).where(clash)).first() is not None:
                    raise Conflict(str(e.orig)) from e
            raise

    def create_all_if_device_active(self, jobs) -> bool:
        """Task 71: the jobs of one multi-recipient send (all for ONE device), all or nothing: one transaction under the
        device row lock, as ``create_if_device_active``. False (nothing written) when the device is not ``active``;
        Conflict (nothing written) when any idempotency key is taken meanwhile."""
        jobs = list(jobs)
        if not jobs:
            return True
        if len({j.device_id for j in jobs}) != 1:
            raise ValueError("create_all_if_device_active: jobs of one device only")
        d = s.devices
        try:
            with self.engine.begin() as c:
                if not c.execute(update(d).where(d.c.id == jobs[0].device_id, d.c.status == "active")
                                 .values(status=d.c.status)).rowcount:
                    return False
                for job in jobs:
                    c.execute(insert(t).values(**to_values(job, t)))
                return True
        except IntegrityError as e:
            with self.engine.connect() as c:
                for job in jobs:
                    clash = t.c.id == job.id
                    if job.idempotency_key is not None:
                        clash = clash | ((t.c.account_id == job.account_id) & (t.c.idempotency_key == job.idempotency_key))
                    if c.execute(select(t.c.id).where(clash)).first() is not None:
                        raise Conflict(str(e.orig)) from e
            raise

    def announce(self, job_ids) -> None:
        """Jobs changed inside another repository's transaction (see SqlDeviceRepo.transition): no-op here; the live
        wrapper publishes ``job.updated`` for them."""

    def get(self, job_id):
        return self._one(Job, select(t).where(t.c.id == job_id))

    def by_idempotency_key(self, account_id, key):
        return self._one(Job, select(t).where(t.c.account_id == account_id, t.c.idempotency_key == key))

    def lease_next(self, device_id, now, lease_s, *, allow_mms=True, mms_lease_s=None):
        """Claim the oldest queued job for the device (MMS: only when ``allow_mms``, with ``mms_lease_s``).

        Optimistic: pick a candidate id, then ``UPDATE ... WHERE id=:id AND state='queued'``.
        Only one concurrent caller can see rowcount==1 for a given job, so a job is leased
        at most once without dialect-specific locking or RETURNING.
        """
        while True:
            # Separate transactions: a snapshot taken by the SELECT must not be reused by the
            # UPDATE (MariaDB/MySQL REPEATABLE READ raises 1020 "record has changed" otherwise).
            with self.engine.connect() as c:
                q = select(t.c.id, t.c.kind).where(t.c.device_id == device_id, t.c.state == "queued")
                if not allow_mms:
                    q = q.where(t.c.kind != "mms")
                row = c.execute(q.order_by(t.c.created_ts, t.c.id).limit(1)).first()
            if row is None:
                return None
            cand = row.id
            secs = mms_lease_s if row.kind == "mms" and mms_lease_s else lease_s
            won = self._exec(
                update(t).where(t.c.id == cand, t.c.state == "queued")
                .values(state="leased", lease_expires_ts=now + secs, updated_ts=now))
            if won == 1:
                return self.get(cand)

    def set_state(self, job_id, state, now, *, expect=None, failure_reason=None):
        stmt = update(t).where(t.c.id == job_id)
        if expect is not None:
            stmt = stmt.where(t.c.state == expect)
        vals = {"state": state, "updated_ts": now}
        if failure_reason is not None:
            vals["failure_reason"] = failure_reason
        return self._exec(stmt.values(**vals)) == 1

    def update_segments(self, job_id, now, *, total=None, sent=None, delivered=None, failed=None):
        vals = {"segments_total": total, "segments_sent": sent,
                "segments_delivered": delivered, "segments_failed": failed}
        vals = {k: v for k, v in vals.items() if v is not None}
        self._exec(update(t).where(t.c.id == job_id).values(updated_ts=now, **vals))

    def record_doorbell(self, job_id, attempts, next_ts):
        self._exec(update(t).where(t.c.id == job_id)
                   .values(doorbell_attempts=attempts, next_doorbell_ts=next_ts))

    def list_due_doorbells(self, now, limit=100):
        return self._all(Job, select(t).where(t.c.state == "queued", t.c.next_doorbell_ts.is_not(None),
                                               t.c.next_doorbell_ts <= now)
                         .order_by(t.c.next_doorbell_ts, t.c.id).limit(limit))

    def list_expired_leases(self, now):
        return self._all(Job, select(t).where(t.c.state == "leased", t.c.lease_expires_ts < now)
                         .order_by(t.c.lease_expires_ts, t.c.id))

    def list_stale_queued(self, now, ttl):
        return self._all(Job, select(t).where(t.c.state == "queued", t.c.created_ts <= now - ttl)
                         .order_by(t.c.created_ts, t.c.id))

    def list_queued_for_device(self, device_id):
        return self._all(Job, select(t).where(t.c.device_id == device_id, t.c.state == "queued")
                         .order_by(t.c.created_ts, t.c.id))

    def count_queued(self):
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(t).where(t.c.state == "queued")).scalar_one()

    def list_for_account(self, account_id, *, limit=50, before_ts=None):
        stmt = select(t).where(t.c.account_id == account_id)
        if before_ts is not None:
            stmt = stmt.where(t.c.created_ts < before_ts)
        return self._all(Job, stmt.order_by(t.c.created_ts.desc(), t.c.id.desc()).limit(limit))

    # ---- Task 53: jobs as conversation entries (ts_ms = created_ts * 1000, ordering (created_ts, id)) ----
    def search_recent(self, account_id, since_ts, limit=1000, device_id=None):
        """Task 39: the account's jobs created at/after ``since_ts`` (seconds), newest first (search candidates)."""
        stmt = select(t).where(t.c.account_id == account_id, t.c.created_ts >= since_ts)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        return self._all(Job, stmt.order_by(t.c.created_ts.desc(), t.c.id).limit(limit))

    def list_page(self, account_id, *, address_blind=None, device_id=None, after=None, limit=50, descending=False):
        """Ascending (created_ts*1000, id) page; ``after`` is the (ts_ms, id) keyset of the last entry already seen
        (it may come from a message row, so ts_ms need not be a multiple of 1000). ``descending`` (Task 54): newest first,
        ``after`` bounds from above (entries strictly older than it)."""
        stmt = select(t).where(t.c.account_id == account_id)
        if address_blind is not None:
            stmt = stmt.where(t.c.to_blind == address_blind)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if descending:
            if after is not None:
                ts, jid = after
                secs = ts // 1000
                if ts % 1000 == 0:
                    stmt = stmt.where(or_(t.c.created_ts < secs, and_(t.c.created_ts == secs, t.c.id < jid)))
                else:
                    stmt = stmt.where(t.c.created_ts <= secs)      # created_ts*1000 < ts  <=>  created_ts <= ts//1000
            return self._all(Job, stmt.order_by(t.c.created_ts.desc(), t.c.id.desc()).limit(limit))
        if after is not None:
            ts, jid = after
            secs = ts // 1000
            if ts % 1000 == 0:
                stmt = stmt.where(or_(t.c.created_ts > secs, and_(t.c.created_ts == secs, t.c.id > jid)))
            else:
                stmt = stmt.where(t.c.created_ts > secs)
        return self._all(Job, stmt.order_by(t.c.created_ts, t.c.id).limit(limit))

    def list_conversations(self, account_id, *, device_id=None, limit=None, blinds=None):
        """Distinct recipients, most recent first: [(latest_job, count)]. ``blinds`` restricts to those recipients."""
        agg = select(t.c.to_blind, func.max(t.c.created_ts).label("last_ts"),
                     func.count().label("n")).where(t.c.account_id == account_id)
        if device_id is not None:
            agg = agg.where(t.c.device_id == device_id)
        if blinds is not None:
            if not blinds:
                return []
            agg = agg.where(t.c.to_blind.in_(list(blinds)))
        agg = agg.group_by(t.c.to_blind).order_by(func.max(t.c.created_ts).desc(), t.c.to_blind)
        if limit is not None:
            agg = agg.limit(limit)
        with self.engine.connect() as c:
            groups = c.execute(agg).all()
        if not groups:
            return []
        stmt = select(t).where(t.c.account_id == account_id,
                               tuple_(t.c.to_blind, t.c.created_ts).in_([(g.to_blind, g.last_ts) for g in groups]))
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        latest = {}
        for j in self._all(Job, stmt.order_by(t.c.id)):
            latest.setdefault((j.to_blind, j.created_ts), j)
        return [(latest[(g.to_blind, g.last_ts)], g.n) for g in groups]

    def unmatched_near(self, account_id, device_id, address_blind, ts_ms, window_ms, kind="sms"):
        """Jobs of ``kind`` for that recipient/device created within ``window_ms`` of ``ts_ms`` that no upload has claimed
        yet. The SMS Sent-copy match only looks at SMS jobs (an MMS job is matched by its Message-ID, never by text)."""
        lo = -((-(ts_ms - window_ms)) // 1000)          # ceil
        hi = (ts_ms + window_ms) // 1000                # floor
        return self._all(Job, select(t).where(
            t.c.account_id == account_id, t.c.device_id == device_id, t.c.to_blind == address_blind,
            t.c.created_ts >= lo, t.c.created_ts <= hi, t.c.matched_device_msg_id.is_(None), t.c.kind == kind)
            .order_by(t.c.created_ts, t.c.id))

    def claim_upload(self, job_id, device_msg_id):
        return self._exec(update(t).where(t.c.id == job_id, t.c.matched_device_msg_id.is_(None))
                          .values(matched_device_msg_id=device_msg_id)) == 1

    def by_matched_upload(self, device_id, device_msg_id):
        return self._one(Job, select(t).where(t.c.device_id == device_id,
                                              t.c.matched_device_msg_id == device_msg_id))
