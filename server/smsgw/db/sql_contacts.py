"""Synced-contacts repository. Rows are opaque (the service encrypts); the snapshot swap lives in ``apply_page``."""
from __future__ import annotations

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from . import schema as s
from .repos import Conflict, Contact, ContactSync
from .sql_common import Base

t, cs = s.contacts, s.contact_syncs


class _Abort(Exception):
    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


class SqlContactRepo(Base):
    def ids_for_sources(self, device_id, source_ids):
        out: dict[str, str] = {}
        ids = list(source_ids)
        with self.engine.connect() as c:
            for i in range(0, len(ids), 400):
                for r in c.execute(select(t.c.source_id, t.c.id).where(
                        t.c.device_id == device_id, t.c.source_id.in_(ids[i:i + 400]))):
                    out[r.source_id] = r.id
        return out

    def apply_page(self, device_id, account_id, sync_id, seq, rows, final, now, max_total):
        """One page of a snapshot upload, in ONE transaction. Returns (status, marked, removed).

        status: ``ok`` | ``superseded`` (a page > 0 of a sync that is not the device's current one) | ``too_many``
        (the snapshot would exceed ``max_total``; nothing is written). Rows of the previous snapshot stay readable
        until the ``final`` page, which deletes every row of the device not marked with ``sync_id`` and records
        ``last_complete_ts``/``count`` in the same transaction (so readers see old OR new, never a mix of deletes)."""
        try:
            with self.engine.begin() as c:
                st = c.execute(select(cs).where(cs.c.device_id == device_id)).first()
                if st is None:
                    if seq != 0:
                        raise _Abort("superseded")
                    c.execute(insert(cs).values(device_id=device_id, sync_id=sync_id, started_ts=now,
                                                updated_ts=now, last_complete_ts=None, count=0))
                elif st.sync_id != sync_id:
                    if seq != 0:
                        raise _Abort("superseded")      # a newer sync superseded this one: its pages are stale
                    c.execute(update(cs).where(cs.c.device_id == device_id).values(
                        sync_id=sync_id, started_ts=now, updated_ts=now))
                else:
                    c.execute(update(cs).where(cs.c.device_id == device_id).values(updated_ts=now))
                for r in rows:
                    n = c.execute(update(t).where(t.c.device_id == device_id, t.c.source_id == r.source_id,
                                                  t.c.id == r.id).values(
                        sync_id=sync_id, name_enc=r.name_enc, numbers_enc=r.numbers_enc,
                        number_blinds=r.number_blinds, updated_ts=now)).rowcount
                    if n == 0:
                        c.execute(insert(t).values(
                            id=r.id, account_id=account_id, device_id=device_id, source_id=r.source_id,
                            sync_id=sync_id, name_enc=r.name_enc, numbers_enc=r.numbers_enc,
                            number_blinds=r.number_blinds, updated_ts=now))
                marked = c.execute(select(func.count()).select_from(t).where(
                    t.c.device_id == device_id, t.c.sync_id == sync_id)).scalar_one()
                if marked > max_total:
                    raise _Abort("too_many")
                removed = 0
                if final:
                    removed = c.execute(delete(t).where(t.c.device_id == device_id,
                                                        t.c.sync_id != sync_id)).rowcount
                    c.execute(update(cs).where(cs.c.device_id == device_id).values(
                        last_complete_ts=now, count=marked))
                return "ok", marked, removed
        except _Abort as a:
            return a.status, 0, 0
        except IntegrityError as e:
            raise Conflict("contact page conflict") from e

    def list_page(self, account_id, *, device_id=None, after=None, limit=500):
        stmt = select(t).where(t.c.account_id == account_id)
        if device_id is not None:
            stmt = stmt.where(t.c.device_id == device_id)
        if after is not None:
            stmt = stmt.where(t.c.id > after)
        return self._all(Contact, stmt.order_by(t.c.id).limit(limit))

    def get_for_account(self, account_id, contact_id):
        return self._one(Contact, select(t).where(t.c.id == contact_id, t.c.account_id == account_id))

    def sync_states(self, account_id, device_id=None):
        stmt = select(cs).join(s.devices, s.devices.c.id == cs.c.device_id).where(
            s.devices.c.account_id == account_id)
        if device_id is not None:
            stmt = stmt.where(cs.c.device_id == device_id)
        return self._all(ContactSync, stmt.order_by(cs.c.device_id))

    def count_for_device(self, device_id):
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(t).where(t.c.device_id == device_id)).scalar_one()

    def delete_for_device(self, device_id):
        with self.engine.begin() as c:
            n = c.execute(delete(t).where(t.c.device_id == device_id)).rowcount
            c.execute(delete(cs).where(cs.c.device_id == device_id))
        return n

    def delete_for_account(self, account_id):
        with self.engine.begin() as c:
            devs = [r.id for r in c.execute(select(s.devices.c.id).where(s.devices.c.account_id == account_id))]
            n = c.execute(delete(t).where(t.c.account_id == account_id)).rowcount
            for d in devs:
                c.execute(delete(cs).where(cs.c.device_id == d))
        return len(devs), n
