"""Message repository (timestamps are epoch milliseconds)."""
from __future__ import annotations

from sqlalchemy import and_, func, insert, or_, select, tuple_

from . import schema as s
from .repos import Conflict, Message
from .sql_common import Base, new_id

t = s.messages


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

    def list_conversation(self, account_id, address_blind, *, limit=50, before_ts_ms=None):
        stmt = select(t).where(t.c.account_id == account_id, t.c.address_blind == address_blind)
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

    def list_page(self, account_id, *, address_blind=None, device_id=None, after=None, limit=50):
        """Ascending (ts_ms, id) page; ``after`` is the (ts_ms, id) of the last row already seen."""
        stmt = select(t).where(t.c.account_id == account_id)
        if address_blind is not None:
            stmt = stmt.where(t.c.address_blind == address_blind)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if after is not None:
            ts, mid = after
            stmt = stmt.where(or_(t.c.ts_ms > ts, and_(t.c.ts_ms == ts, t.c.id > mid)))
        return self._all(Message, stmt.order_by(t.c.ts_ms, t.c.id).limit(limit))

    def list_conversations(self, account_id, *, device_id=None, limit=100):
        """Distinct addresses, most recent first: [(message_with_latest_ts, count)]."""
        agg = select(t.c.address_blind, func.max(t.c.ts_ms).label("last_ts"),
                     func.count().label("n")).where(t.c.account_id == account_id)
        if device_id is not None:
            agg = agg.where(t.c.device_id == device_id)
        with self.engine.connect() as c:
            groups = c.execute(agg.group_by(t.c.address_blind)
                               .order_by(func.max(t.c.ts_ms).desc(), t.c.address_blind)
                               .limit(limit)).all()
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
