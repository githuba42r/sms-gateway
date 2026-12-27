"""One-time account tokens and the outgoing-mail outbox."""
from __future__ import annotations

from sqlalchemy import delete, exists, insert, select, update

from . import schema as s
from .repos import AccountToken, OutboxRow
from .sql_common import Base, new_id


class SqlAccountTokenRepo(Base):
    def issue(self, account_id, kind, token_hash, *, expires_ts, now, meta=None) -> str:
        t = s.account_tokens
        tid = new_id()
        with self.engine.begin() as c:     # old live tokens die in the same transaction the new one is born
            c.execute(update(t).where(t.c.account_id == account_id, t.c.kind == kind, t.c.used_ts.is_(None))
                      .values(used_ts=now))
            c.execute(insert(t).values(id=tid, account_id=account_id, kind=kind, token_hash=token_hash,
                                       expires_ts=expires_ts, used_ts=None, meta=meta, created_ts=now))
        return tid

    def consume(self, token_hash, kinds, now):
        t = s.account_tokens
        # the single statement is the guard: used_ts IS NULL AND expires_ts > now, rowcount 1 means we won
        won = self._exec(update(t).where(t.c.token_hash == token_hash, t.c.kind.in_(list(kinds)),
                                         t.c.used_ts.is_(None), t.c.expires_ts > now).values(used_ts=now))
        if won != 1:
            return None
        return self._one(AccountToken, select(t).where(t.c.token_hash == token_hash))

    def consume_live_for_account(self, account_id, kind, now):
        t = s.account_tokens
        with self.engine.begin() as c:
            row = c.execute(select(t.c.id).where(t.c.account_id == account_id, t.c.kind == kind, t.c.used_ts.is_(None),
                                                 t.c.expires_ts > now).order_by(t.c.created_ts.desc()).limit(1)).first()
            if row is None:
                return None
            won = c.execute(update(t).where(t.c.id == row[0], t.c.used_ts.is_(None), t.c.expires_ts > now)
                            .values(used_ts=now)).rowcount
            if won != 1:
                return None
        return self._one(AccountToken, select(t).where(t.c.id == row[0]))

    def live_by_hash(self, token_hash, kinds, now):
        t = s.account_tokens
        return self._one(AccountToken, select(t).where(t.c.token_hash == token_hash, t.c.kind.in_(list(kinds)),
                                                       t.c.used_ts.is_(None), t.c.expires_ts > now))

    def live_by_id(self, token_id, kind, now):
        t = s.account_tokens
        return self._one(AccountToken, select(t).where(t.c.id == token_id, t.c.kind == kind,
                                                       t.c.used_ts.is_(None), t.c.expires_ts > now))

    def list_live_for_account(self, account_id, kinds, now):
        t = s.account_tokens
        return self._all(AccountToken, select(t).where(t.c.account_id == account_id, t.c.kind.in_(list(kinds)),
                                                       t.c.used_ts.is_(None), t.c.expires_ts > now).order_by(t.c.created_ts, t.c.id))

    def consume_by_id(self, token_id, kind, now):
        t = s.account_tokens
        won = self._exec(update(t).where(t.c.id == token_id, t.c.kind == kind, t.c.used_ts.is_(None),
                                         t.c.expires_ts > now).values(used_ts=now))
        if won != 1:
            return None
        return self._one(AccountToken, select(t).where(t.c.id == token_id))

    def unconsume(self, token_id):
        self._exec(update(s.account_tokens).where(s.account_tokens.c.id == token_id).values(used_ts=None))

    def unconsume_if_latest(self, token_id, account_id, kind, now):
        t = s.account_tokens
        # One UPDATE; the NOT EXISTS reads a derived table over the same table so MySQL/MariaDB accept it (error 1093 otherwise).
        live = (select(t.c.id).where(t.c.account_id == account_id, t.c.kind == kind, t.c.used_ts.is_(None),
                                     t.c.expires_ts > now).subquery("live"))
        return self._exec(update(t).where(t.c.id == token_id, t.c.account_id == account_id, t.c.kind == kind,
                                          t.c.used_ts.is_not(None), ~exists().where(live.c.id.is_not(None)))
                          .values(used_ts=None)) == 1

    def revoke(self, account_id, kind, now):
        t = s.account_tokens
        self._exec(update(t).where(t.c.account_id == account_id, t.c.kind == kind, t.c.used_ts.is_(None))
                   .values(used_ts=now))

    def delete_for_account(self, account_id):
        self._exec(delete(s.account_tokens).where(s.account_tokens.c.account_id == account_id))


class SqlOutboxRepo(Base):
    def add(self, payload_enc, now) -> str:
        oid = new_id()
        self._exec(insert(s.outbox).values(id=oid, payload_enc=payload_enc, attempts=0, next_attempt_ts=now,
                                           status="pending", created_ts=now))
        return oid

    def get(self, outbox_id):
        return self._one(OutboxRow, select(s.outbox).where(s.outbox.c.id == outbox_id))

    def due(self, now, limit=50):
        t = s.outbox
        return self._all(OutboxRow, select(t).where(t.c.status == "pending", t.c.next_attempt_ts <= now)
                         .order_by(t.c.next_attempt_ts, t.c.id).limit(limit))

    def list_pending(self):
        return self._all(OutboxRow, select(s.outbox).where(s.outbox.c.status == "pending"))

    def claim(self, outbox_id, *, expected_next_ts, new_next_ts) -> bool:
        t = s.outbox
        return self._exec(update(t).where(t.c.id == outbox_id, t.c.status == "pending",
                                          t.c.next_attempt_ts == expected_next_ts)
                          .values(next_attempt_ts=new_next_ts, attempts=t.c.attempts + 1)) == 1

    def retry_at(self, outbox_id, ts):
        self._exec(update(s.outbox).where(s.outbox.c.id == outbox_id, s.outbox.c.status == "pending")
                   .values(next_attempt_ts=ts))

    def fail(self, outbox_id):
        self._exec(update(s.outbox).where(s.outbox.c.id == outbox_id).values(status="failed", payload_enc=b""))

    def delete(self, outbox_id):
        self._exec(delete(s.outbox).where(s.outbox.c.id == outbox_id))
