"""Web-side contacts and the phone change queue (Task 58). Rows are opaque (the service encrypts)."""
from __future__ import annotations

from sqlalchemy import delete, func, insert, select, update

from . import schema as s
from .repos import ContactChange, WebContact
from .sql_common import Base, to_values

w, ch = s.web_contacts, s.contact_changes


class SqlContactBookRepo(Base):
    # ---- web contacts ----
    def add_web(self, c):
        with self.engine.begin() as cn:
            cn.execute(insert(w).values(**to_values(c, w)))

    def get_web(self, account_id, web_id):
        return self._one(WebContact, select(w).where(w.c.id == web_id, w.c.account_id == account_id))

    def update_web(self, c):
        vals = {k: v for k, v in to_values(c, w).items() if k not in ("id", "account_id", "created_ts")}
        self._exec(update(w).where(w.c.id == c.id, w.c.account_id == c.account_id).values(**vals))

    def list_web(self, account_id):
        return self._all(WebContact, select(w).where(w.c.account_id == account_id).order_by(w.c.id))

    def count_web(self, account_id):
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(w).where(w.c.account_id == account_id)).scalar_one()

    def delete_web(self, web_id):
        with self.engine.begin() as c:       # the changes cascade (explicit too, for engines without FK enforcement)
            c.execute(delete(ch).where(ch.c.web_contact_id == web_id))
            c.execute(delete(w).where(w.c.id == web_id))

    def set_web_key(self, web_id, phone_key):
        with self.engine.begin() as c:
            c.execute(update(w).where(w.c.id == web_id).values(phone_key=phone_key))
            c.execute(update(ch).where(ch.c.web_contact_id == web_id, ch.c.state == "pending")
                      .values(contact_key=phone_key))

    # ---- changes ----
    def add_change(self, c):
        with self.engine.begin() as cn:
            top = cn.execute(select(func.max(ch.c.seq)).where(ch.c.account_id == c.account_id)).scalar_one()
            vals = to_values(c, ch)
            vals["seq"] = (top or 0) + 1
            cn.execute(insert(ch).values(**vals))
        return self._one(ContactChange, select(ch).where(ch.c.id == c.id))

    def changes_for_account(self, account_id):
        return self._all(ContactChange, select(ch).where(ch.c.account_id == account_id).order_by(ch.c.seq))

    def pending_for_device(self, device_id, after_seq=0):
        return self._all(ContactChange, select(ch).where(ch.c.device_id == device_id, ch.c.state == "pending",
                                                         ch.c.seq > after_seq).order_by(ch.c.seq))

    def get_change(self, device_id, change_id):
        return self._one(ContactChange, select(ch).where(ch.c.id == change_id, ch.c.device_id == device_id))

    def update_change(self, change_id, **values):
        self._exec(update(ch).where(ch.c.id == change_id).values(**values))

    def close_change_if_pending(self, change_id, **values) -> bool:
        """Task 71 (N5): compare-and-swap on ``pending``: of two racing result posts only one closes the change."""
        return self._exec(update(ch).where(ch.c.id == change_id, ch.c.state == "pending").values(**values)) == 1

    def delete_changes(self, ids):
        ids = list(ids)
        with self.engine.begin() as c:
            for i in range(0, len(ids), 400):
                c.execute(delete(ch).where(ch.c.id.in_(ids[i:i + 400])))

    def expire(self, created_before, now):
        return self._exec(update(ch).where(ch.c.state == "pending", ch.c.created_ts < created_before)
                          .values(state="failed", reason="expired", updated_ts=now))

    def has_pending(self, device_id):
        with self.engine.connect() as c:
            return c.execute(select(ch.c.id).where(ch.c.device_id == device_id, ch.c.state == "pending")
                             .limit(1)).first() is not None

    def purge_device(self, device_id):
        """The pairing ends (or its synced contacts are forgotten): queued changes go, web contacts become web only."""
        with self.engine.begin() as c:
            c.execute(delete(ch).where(ch.c.device_id == device_id))
            c.execute(update(w).where(w.c.device_id == device_id).values(device_id=None, phone_key=None,
                                                                         deleted=False))
            c.execute(delete(w).where(w.c.device_id.is_(None), w.c.deleted.is_(True)))

    def purge_account_synced(self, account_id):
        with self.engine.begin() as c:
            c.execute(delete(ch).where(ch.c.account_id == account_id))
            c.execute(update(w).where(w.c.account_id == account_id).values(device_id=None, phone_key=None))
            c.execute(delete(w).where(w.c.account_id == account_id, w.c.deleted.is_(True)))

    def reconcile(self, device_id, started_ts):
        """A snapshot that started at ``started_ts`` completed: changes the phone applied before it are now part of the
        snapshot. Deletes those changes and the web contacts whose every change is applied (the phone is truth now)."""
        with self.engine.begin() as c:
            rows = list(c.execute(select(ch).where(ch.c.device_id == device_id)))
            done = [r for r in rows if r.state == "applied" and r.applied_ts is not None and r.applied_ts < started_ts]
            done_ids = {r.id for r in done}
            by_web: dict[str, list] = {}
            for r in rows:
                if r.web_contact_id:
                    by_web.setdefault(r.web_contact_id, []).append(r)
            gone_web = [wid for wid, rs in by_web.items() if all(r.id in done_ids for r in rs)]
            if gone_web:
                c.execute(delete(ch).where(ch.c.web_contact_id.in_(gone_web)))
                c.execute(delete(w).where(w.c.id.in_(gone_web), w.c.device_id == device_id))
            rest = [r.id for r in done if r.web_contact_id not in gone_web]
            if rest:
                c.execute(delete(ch).where(ch.c.id.in_(rest)))
            return len(done)
