"""Message repository (timestamps are epoch milliseconds)."""
from __future__ import annotations

import dataclasses

from sqlalchemy import and_, delete, func, insert, or_, select, tuple_, update
from sqlalchemy.exc import IntegrityError

from . import schema as s
from .repos import Conflict, Job, Message
from .sql_attachments import blob_ids_where, drop_unreferenced_blobs
from .sql_common import Base, new_id, now_s, to_entity

t = s.messages
tb = s.message_tombstones
st = s.message_stars
rd = s.conversation_reads
TERMINAL_JOB_STATES = ("sent", "delivered", "failed", "expired", "unknown")


class SqlMessageRepo(Base):
    def insert_if_new(self, device_id, device_msg_id, *, account_id, direction, address_enc,
                      address_blind, body_enc, ts_ms, sim_subscription_id=None, message_id=None) -> bool:
        try:
            self._insert(insert(t).values(
                id=message_id or new_id(), account_id=account_id, device_id=device_id, device_msg_id=device_msg_id,
                direction=direction, address_enc=address_enc, address_blind=address_blind,
                body_enc=body_enc, sim_subscription_id=sim_subscription_id, ts_ms=ts_ms),
                select(t.c.id).where(t.c.device_id == device_id, t.c.device_msg_id == device_msg_id))
            return True
        except Conflict:
            return False

    def get(self, message_id):
        return self._one(Message, select(t).where(t.c.id == message_id))

    def get_by_device_msg(self, device_id, device_msg_id):
        return self._one(Message, select(t).where(t.c.device_id == device_id,
                                                   t.c.device_msg_id == device_msg_id))

    def list_conversation(self, account_id, address_blind, *, limit=50, before_ts_ms=None, device_id=None):
        stmt = select(t).where(t.c.account_id == account_id, t.c.address_blind == address_blind)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if before_ts_ms is not None:
            stmt = stmt.where(t.c.ts_ms < before_ts_ms)
        return self._all(Message, stmt.order_by(t.c.ts_ms.desc(), t.c.id).limit(limit))

    def list_for_account(self, account_id, *, after_ts_ms=0, limit=100):
        return self._all(Message, select(t).where(t.c.account_id == account_id, t.c.ts_ms > after_ts_ms)
                         .order_by(t.c.ts_ms, t.c.id).limit(limit))

    def search_recent(self, account_id, since_ts_ms, limit=1000, device_id=None):
        stmt = select(t).where(t.c.account_id == account_id, t.c.ts_ms >= since_ts_ms)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        return self._all(Message, stmt.order_by(t.c.ts_ms.desc(), t.c.id).limit(limit))

    def list_page(self, account_id, *, address_blind=None, device_id=None, after=None, limit=50, descending=False):
        """Ascending (ts_ms, id) page; ``after`` is the (ts_ms, id) of the last row already seen. ``descending`` (Task 54)
        reverses the order: newest first, and ``after`` then bounds from above (rows strictly older than it)."""
        stmt = select(t).where(t.c.account_id == account_id)
        if address_blind is not None:
            stmt = stmt.where(t.c.address_blind == address_blind)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if descending:
            if after is not None:
                ts, mid = after
                stmt = stmt.where(or_(t.c.ts_ms < ts, and_(t.c.ts_ms == ts, t.c.id < mid)))
            return self._all(Message, stmt.order_by(t.c.ts_ms.desc(), t.c.id.desc()).limit(limit))
        if after is not None:
            ts, mid = after
            stmt = stmt.where(or_(t.c.ts_ms > ts, and_(t.c.ts_ms == ts, t.c.id > mid)))
        return self._all(Message, stmt.order_by(t.c.ts_ms, t.c.id).limit(limit))

    def list_conversations(self, account_id, *, device_id=None, limit=100, blinds=None):
        """Distinct addresses, most recent first: [(message_with_latest_ts, count)]; ``blinds`` restricts them."""
        agg = select(t.c.address_blind, func.max(t.c.ts_ms).label("last_ts"),
                     func.count().label("n")).where(t.c.account_id == account_id)
        if device_id is not None:
            agg = agg.where(t.c.device_id == device_id)
        if blinds is not None:
            if not blinds:
                return []
            agg = agg.where(t.c.address_blind.in_(list(blinds)))
        agg = agg.group_by(t.c.address_blind).order_by(func.max(t.c.ts_ms).desc(), t.c.address_blind)
        if limit is not None:
            agg = agg.limit(limit)
        with self.engine.connect() as c:
            groups = c.execute(agg).all()
        if not groups:
            return []
        stmt = select(t).where(t.c.account_id == account_id,
                               tuple_(t.c.address_blind, t.c.ts_ms).in_(
                                   [(g.address_blind, g.last_ts) for g in groups]))
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        latest = {}
        for m in self._all(Message, stmt.order_by(t.c.id)):
            latest.setdefault((m.address_blind, m.ts_ms), m)
        return [(latest[(g.address_blind, g.last_ts)], g.n) for g in groups]

    def max_device_ts(self, device_id):
        with self.engine.connect() as c:
            return c.execute(select(func.max(t.c.ts_ms)).where(t.c.device_id == device_id)).scalar_one()

    def out_job_candidates(self, account_id, *, device_id=None, address_blind=None, window_ms, limit=5000):
        """(out message, job) pairs on the same device and recipient whose times are within ``window_ms`` and whose job
        no upload has claimed. Bodies are NOT compared here (they are encrypted): the caller decrypts the few candidates."""
        j = s.jobs
        stmt = (select(t, *[c.label("j_" + c.name) for c in j.c])
                .select_from(t.join(j, and_(j.c.account_id == t.c.account_id, j.c.device_id == t.c.device_id,
                                            j.c.to_blind == t.c.address_blind)))
                .where(t.c.account_id == account_id, t.c.direction == "out", j.c.matched_device_msg_id.is_(None),
                       t.c.kind == "sms", j.c.kind == "sms",          # SMS only: an MMS copy is matched by its Message-ID
                       t.c.ts_ms >= j.c.created_ts * 1000 - window_ms,
                       t.c.ts_ms <= j.c.created_ts * 1000 + window_ms)
                .order_by(t.c.ts_ms, t.c.id, j.c.id).limit(limit))
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if address_blind is not None:
            stmt = stmt.where(t.c.address_blind == address_blind)
        out = []
        with self.engine.connect() as c:
            for r in c.execute(stmt):
                m = r._mapping
                out.append((to_entity(Message, r),
                            Job(**{f.name: m["j_" + f.name] for f in dataclasses.fields(Job)})))
        return out

    # ---- Task 55: deletion with tombstones (dedupe keys only, no content) ----
    def is_tombstoned(self, device_id, device_msg_id):
        with self.engine.connect() as c:
            return c.execute(select(tb.c.id).where(tb.c.device_id == device_id,
                                                   tb.c.device_msg_id == device_msg_id)).first() is not None

    def claim_job_tombstone(self, device_id, address_blind, body_blind, ts_ms, window_ms, device_msg_id):
        """An uploaded SENT-box text equal to a deleted job's (same recipient, body hash, time within ``window_ms``):
        the nearest unclaimed job tombstone is claimed by recording the upload's key (the next upload of the same key is
        then a plain message tombstone). True = the upload is to be ignored."""
        cands = []
        with self.engine.connect() as c:
            for r in c.execute(select(tb.c.id, tb.c.ts_ms).where(
                    tb.c.device_id == device_id, tb.c.kind == "job", tb.c.address_blind == address_blind,
                    tb.c.body_blind == body_blind, tb.c.device_msg_id.is_(None),
                    tb.c.mms_message_id_blind.is_(None),      # an MMS job's tombstone is claimed by Message-ID, not by text
                    tb.c.ts_ms >= ts_ms - window_ms, tb.c.ts_ms <= ts_ms + window_ms)):
                cands.append((abs(r.ts_ms - ts_ms), r.id))
        for _, tid in sorted(cands):
            try:
                if self._exec(update(tb).where(tb.c.id == tid, tb.c.device_msg_id.is_(None))
                              .values(device_msg_id=device_msg_id)) == 1:
                    return True
            except IntegrityError:
                return True          # the key is already tombstoned
        return False

    @staticmethod
    def _tomb_msg(c, account_id, device_id, device_msg_id, now):
        if c.execute(select(tb.c.id).where(tb.c.device_id == device_id,
                                           tb.c.device_msg_id == device_msg_id)).first() is None:
            c.execute(insert(tb).values(id=new_id(), account_id=account_id, device_id=device_id, kind="msg",
                                        device_msg_id=device_msg_id, deleted_ts=now))

    @staticmethod
    def _unstar(c, account_id, entry_id):
        c.execute(delete(st).where(st.c.account_id == account_id, st.c.entry_id == entry_id))

    def _del_message(self, c, account_id, message_id, now):
        row = c.execute(select(t).where(t.c.id == message_id, t.c.account_id == account_id)).first()
        if row is None:
            return None
        m = to_entity(Message, row)
        blobs = blob_ids_where(c, s.attachments.c.message_id == message_id)      # MMS parts cascade with the row
        if c.execute(delete(t).where(t.c.id == message_id)).rowcount != 1:
            return None
        drop_unreferenced_blobs(c, blobs)
        self._tomb_msg(c, account_id, m.device_id, m.device_msg_id, now)
        self._unstar(c, account_id, message_id)
        return m

    def _del_job(self, c, account_id, job_id, body_blind, hidden_message_ids, now):
        """-> (status, job, keys): keys = [(device_id, device_msg_id)] of the phone-side messages that went with the job."""
        j = s.jobs
        row = c.execute(select(j).where(j.c.id == job_id, j.c.account_id == account_id)).first()
        if row is None:
            return "not_found", None, []
        job = to_entity(Job, row)
        if job.state not in TERMINAL_JOB_STATES:
            return "not_deletable", job, []
        blobs = blob_ids_where(c, s.attachments.c.job_id == job_id)              # MMS attachments cascade with the job
        if c.execute(delete(j).where(j.c.id == job_id, j.c.state.in_(TERMINAL_JOB_STATES))).rowcount != 1:
            return "not_deletable", job, []
        drop_unreferenced_blobs(c, blobs)
        keys = []
        if job.matched_device_msg_id:
            self._tomb_msg(c, account_id, job.device_id, job.matched_device_msg_id, now)
            keys.append((job.device_id, job.matched_device_msg_id))
        else:
            c.execute(insert(tb).values(id=new_id(), account_id=account_id, device_id=job.device_id, kind="job",
                                        address_blind=job.to_blind, body_blind=body_blind,
                                        ts_ms=job.created_ts * 1000, deleted_ts=now,
                                        mms_message_id_blind=job.mms_message_id_blind))
        self._unstar(c, account_id, job_id)
        for mid in hidden_message_ids:
            m = self._del_message(c, account_id, mid, now)
            if m is not None:
                keys.append((m.device_id, m.device_msg_id))
        return "deleted", job, keys

    def delete_message(self, account_id, message_id, now=None):
        """Deletes the account's stored message and leaves a tombstone, ONE transaction. Returns the deleted Message or None."""
        now = now if now is not None else now_s()
        with self.engine.begin() as c:
            return self._del_message(c, account_id, message_id, now)

    def delete_job(self, account_id, job_id, body_blind, hidden_message_ids=(), now=None):
        """Deletes a terminal job of the account (+ the stored SENT-box duplicates in ``hidden_message_ids``) and leaves
        tombstones so the phone's upload of the same text is ignored. ONE transaction.
        Returns (status, job): "deleted" | "not_found" | "not_deletable"."""
        now = now if now is not None else now_s()
        with self.engine.begin() as c:
            status, job, _ = self._del_job(c, account_id, job_id, body_blind, hidden_message_ids, now)
            return status, job

    # ---- Task 56: bulk delete of a conversation (one transaction) ----
    def bulk_delete(self, account_id, message_ids, jobs, now=None):
        """``message_ids``: stored messages to delete; ``jobs``: [(job_id, body_blind, hidden_message_ids)]. One transaction;
        entries that vanished or (jobs) became active meanwhile are skipped. Returns
        {"messages": n, "jobs": n, "skipped": n, "keys": [(device_id, device_msg_id)]}: ``keys`` are the phone-side message
        keys that were removed from the gateway (a later phone-side delete command hooks in here)."""
        now = now if now is not None else now_s()
        out = {"messages": 0, "jobs": 0, "skipped": 0, "keys": []}
        with self.engine.begin() as c:
            for mid in message_ids:
                m = self._del_message(c, account_id, mid, now)
                if m is None:
                    out["skipped"] += 1
                else:
                    out["messages"] += 1
                    out["keys"].append((m.device_id, m.device_msg_id))
            for jid, body_blind, hidden in jobs:
                status, _, keys = self._del_job(c, account_id, jid, body_blind, hidden, now)
                if status == "deleted":
                    out["jobs"] += 1
                    out["keys"].extend(keys)
                else:
                    out["skipped"] += 1
        return out

    def conversation_rows(self, account_id, address_blind, before_ts_ms=None):
        """Light rows (no content) of the account's stored messages of one conversation: [(id, ts_ms, direction)]."""
        stmt = select(t.c.id, t.c.ts_ms, t.c.direction).where(t.c.account_id == account_id,
                                                              t.c.address_blind == address_blind)
        if before_ts_ms is not None:
            stmt = stmt.where(t.c.ts_ms < before_ts_ms)
        with self.engine.connect() as c:
            return [(r.id, r.ts_ms, r.direction) for r in c.execute(stmt.order_by(t.c.ts_ms, t.c.id))]

    def conversation_jobs(self, account_id, address_blind, before_ts_ms=None):
        j = s.jobs
        stmt = select(j).where(j.c.account_id == account_id, j.c.to_blind == address_blind)
        if before_ts_ms is not None:
            stmt = stmt.where(j.c.created_ts * 1000 < before_ts_ms)
        return self._all(Job, stmt.order_by(j.c.created_ts, j.c.id))

    # ---- Task 56: stars ----
    def star(self, account_id, entry_id, device_id, now=None):
        """Idempotent."""
        now = now if now is not None else now_s()
        with self.engine.begin() as c:
            if c.execute(select(st.c.entry_id).where(st.c.account_id == account_id,
                                                     st.c.entry_id == entry_id)).first() is None:
                c.execute(insert(st).values(account_id=account_id, entry_id=entry_id, device_id=device_id,
                                            starred_ts=now))

    def unstar(self, account_id, entry_id):
        return self._exec(delete(st).where(st.c.account_id == account_id, st.c.entry_id == entry_id))

    def starred_among(self, account_id, entry_ids):
        ids = list(entry_ids)
        out = set()
        with self.engine.connect() as c:
            for k in range(0, len(ids), 400):
                out |= {r.entry_id for r in c.execute(select(st.c.entry_id).where(
                    st.c.account_id == account_id, st.c.entry_id.in_(ids[k:k + 400])))}
        return out

    def starred_ids(self, account_id):
        with self.engine.connect() as c:
            return {r.entry_id for r in c.execute(select(st.c.entry_id).where(st.c.account_id == account_id))}

    # ---- Task 56: read markers ----
    def mark_read(self, account_id, conv_blind, up_to_ms, now=None):
        """Raises the marker to ``up_to_ms`` (never lowers it). True when it changed."""
        now = now if now is not None else now_s()
        upd = (update(rd).where(rd.c.account_id == account_id, rd.c.conv_blind == conv_blind,
                                rd.c.read_up_to_ts < up_to_ms).values(read_up_to_ts=up_to_ms, updated_ts=now))
        with self.engine.begin() as c:
            if c.execute(select(rd.c.conv_blind).where(rd.c.account_id == account_id,
                                                       rd.c.conv_blind == conv_blind)).first() is not None:
                return c.execute(upd).rowcount == 1
        try:
            with self.engine.begin() as c:
                c.execute(insert(rd).values(account_id=account_id, conv_blind=conv_blind, read_up_to_ts=up_to_ms,
                                            updated_ts=now))
            return True
        except IntegrityError:                              # a concurrent request inserted it first
            return self._exec(upd) == 1

    def max_inbound_ts(self, account_id, address_blind):
        with self.engine.connect() as c:
            return c.execute(select(func.max(t.c.ts_ms)).where(
                t.c.account_id == account_id, t.c.address_blind == address_blind, t.c.direction == "in")).scalar_one()

    def unread_counts(self, account_id, floor_ms, *, device_id=None, blinds=None):
        """{address_blind: unread inbound count}: inbound messages newer than the conversation's marker and than ``floor_ms``."""
        if blinds is not None and not blinds:
            return {}
        stmt = (select(t.c.address_blind, func.count().label("n"))
                .select_from(t.outerjoin(rd, and_(rd.c.account_id == t.c.account_id, rd.c.conv_blind == t.c.address_blind)))
                .where(t.c.account_id == account_id, t.c.direction == "in", t.c.ts_ms > floor_ms,
                       or_(rd.c.read_up_to_ts.is_(None), t.c.ts_ms > rd.c.read_up_to_ts)))
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if blinds is not None:
            stmt = stmt.where(t.c.address_blind.in_(list(blinds)))
        with self.engine.connect() as c:
            return {r.address_blind: r.n for r in c.execute(stmt.group_by(t.c.address_blind))}
