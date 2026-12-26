"""Google account links (google_links): the Google (Firebase) accounts an account signs in with."""
from __future__ import annotations

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from . import schema as s
from .repos import Conflict, GoogleLink
from .sql_common import Base, to_values


def lock_account(c, account_id) -> bool:
    """Takes the account row's write lock for the rest of the transaction (a no-op UPDATE: a row lock on PostgreSQL and
    MariaDB, the database write lock on SQLite, where SELECT ... FOR UPDATE does nothing). False when there is no such account."""
    a = s.accounts
    c.execute(update(a).where(a.c.id == account_id).values(session_epoch=a.c.session_epoch))
    return c.execute(select(a.c.id).where(a.c.id == account_id)).first() is not None


def insert_link(c, link: GoogleLink) -> None:
    """Inserts inside the caller's transaction; Conflict when the uid is linked already (anywhere: the unique index is the
    backstop of a concurrent insert, the id being random). The exception rolls the caller's transaction back, so nothing it
    wrote before stays."""
    if c.execute(select(s.google_links.c.id).where(s.google_links.c.uid == link.uid)).first() is not None:
        raise Conflict("google uid already linked")
    try:
        c.execute(insert(s.google_links).values(**to_values(link, s.google_links)))
    except IntegrityError as e:
        raise Conflict("google uid already linked") from e


class SqlGoogleLinkRepo(Base):
    def get(self, link_id):
        return self._one(GoogleLink, select(s.google_links).where(s.google_links.c.id == link_id))

    def by_uid(self, uid):
        return self._one(GoogleLink, select(s.google_links).where(s.google_links.c.uid == uid))

    def list_for_account(self, account_id):
        t = s.google_links
        return self._all(GoogleLink, select(t).where(t.c.account_id == account_id).order_by(t.c.linked_ts, t.c.id))

    def list_all(self):
        t = s.google_links
        return self._all(GoogleLink, select(t).order_by(t.c.account_id, t.c.linked_ts, t.c.id))

    def add(self, link, *, limit) -> str:
        t = s.google_links
        try:
            with self.engine.begin() as c:
                if not lock_account(c, link.account_id):
                    return "not_found"
                if c.execute(select(t.c.id).where(t.c.uid == link.uid)).first() is not None:
                    return "taken"
                n = c.execute(select(func.count()).select_from(t).where(t.c.account_id == link.account_id)).scalar_one()
                if n >= limit:
                    return "limit"
                insert_link(c, link)
        except Conflict:
            return "taken"                  # a concurrent link of the same uid won
        return "ok"

    def touch(self, link_id, ts) -> None:
        self._exec(update(s.google_links).where(s.google_links.c.id == link_id).values(last_used_ts=ts))

    def remove(self, account_id, link_id, *, keep_last_for_users) -> str:
        t, a = s.google_links, s.accounts
        with self.engine.begin() as c:
            if not lock_account(c, account_id):
                return "not_found"
            if c.execute(select(t.c.id).where(t.c.id == link_id, t.c.account_id == account_id)).first() is None:
                return "not_found"
            n = c.execute(select(func.count()).select_from(t).where(t.c.account_id == account_id)).scalar_one()
            role, pw = c.execute(select(a.c.role, a.c.password_hash).where(a.c.id == account_id)).one()
            if n <= 1 and (not pw or (keep_last_for_users and role != "admin")):
                return "last_method"
            c.execute(delete(t).where(t.c.id == link_id, t.c.account_id == account_id))
        return "ok"
