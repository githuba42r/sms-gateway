"""Job repository. ``lease_next`` is atomic via a guarded UPDATE (portable on all backends)."""
from __future__ import annotations

from sqlalchemy import func, insert, select, update

from . import schema as s
from .repos import Job
from .sql_common import Base, to_values

t = s.jobs


class SqlJobRepo(Base):
    def create(self, job: Job) -> Job:
        clash = t.c.id == job.id
        if job.idempotency_key is not None:
            clash = clash | ((t.c.account_id == job.account_id) & (t.c.idempotency_key == job.idempotency_key))
        self._insert(insert(t).values(**to_values(job, t)), select(t.c.id).where(clash))
        return job

    def get(self, job_id):
        return self._one(Job, select(t).where(t.c.id == job_id))

    def by_idempotency_key(self, account_id, key):
        return self._one(Job, select(t).where(t.c.account_id == account_id, t.c.idempotency_key == key))

    def lease_next(self, device_id, now, lease_s):
        """Claim the oldest queued job for the device.

        Optimistic: pick a candidate id, then ``UPDATE ... WHERE id=:id AND state='queued'``.
        Only one concurrent caller can see rowcount==1 for a given job, so a job is leased
        at most once without dialect-specific locking or RETURNING.
        """
        while True:
            # Separate transactions: a snapshot taken by the SELECT must not be reused by the
            # UPDATE (MariaDB/MySQL REPEATABLE READ raises 1020 "record has changed" otherwise).
            with self.engine.connect() as c:
                cand = c.execute(
                    select(t.c.id).where(t.c.device_id == device_id, t.c.state == "queued")
                    .order_by(t.c.created_ts, t.c.id).limit(1)).scalar_one_or_none()
            if cand is None:
                return None
            won = self._exec(
                update(t).where(t.c.id == cand, t.c.state == "queued")
                .values(state="leased", lease_expires_ts=now + lease_s, updated_ts=now))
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
