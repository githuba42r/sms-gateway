"""Number uniqueness (Task 74b, final-review-phoneauth.md H2/M1, the user's design): a phone number is registered on ONE account.

A number "is held" by an account when one of its non-revoked devices reports it as a SIM (``sims.login_bidx``) or it is the
account mobile field (``accounts.mobile_bidx``); a phone is held by an account when one of its non-revoked devices has that
``hardware_id``. Every write that adds a number (pairing, re-pairing, the heartbeat SIM list, the account mobile field) first
takes the number lock row and then checks, in the SAME transaction, so two concurrent writers serialise on every database:

* SQLite: the UPDATE of the lock row is the transaction's first statement and takes the database write lock;
* PostgreSQL (READ COMMITTED): the row lock is held until commit and every later statement sees what the previous holder committed;
* MariaDB (REPEATABLE READ): the lock comes before any plain read, so the snapshot is taken after the previous holder committed.

The lock row lives in ``settings`` (key ``number_claim_lock``) next to the admin mutation lock and is created on first use.
"""
from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from . import schema as s
from .repos import NumberHolder
from .sql_common import Base, new_id

NUMBER_LOCK_KEY = "number_claim_lock"


def ensure_number_lock(engine) -> None:
    t = s.settings
    with engine.connect() as c:
        if c.execute(select(t.c.key).where(t.c.key == NUMBER_LOCK_KEY)).first() is not None:
            return
    try:
        with engine.begin() as c:
            c.execute(insert(t).values(key=NUMBER_LOCK_KEY, value="0"))
    except IntegrityError:
        pass                                    # another process created it first


def take_number_lock(c) -> None:
    """The FIRST statement of the caller's transaction (see the module docstring)."""
    t = s.settings
    if not c.execute(update(t).where(t.c.key == NUMBER_LOCK_KEY).values(value=new_id())).rowcount:
        c.execute(insert(t).values(key=NUMBER_LOCK_KEY, value=new_id()))


def holders_by_bidx(c, account_id: str, bidxs: Iterable[str]) -> dict[str, list[NumberHolder]]:
    """For each login index: the OTHER accounts holding it (devices first, then the mobile field)."""
    want = sorted({b for b in bidxs if b})
    out: dict[str, list[NumberHolder]] = {}
    if not want:
        return out
    d = s.devices
    devs: dict[tuple[str, str], list[str]] = {}
    for bidx, acct, dev in c.execute(
            select(s.sims.c.login_bidx, d.c.account_id, d.c.id).select_from(s.sims.join(d, d.c.id == s.sims.c.device_id))
            .where(s.sims.c.login_bidx.in_(want), d.c.status != "revoked", d.c.account_id != account_id)
            .order_by(d.c.created_ts, d.c.id)):
        devs.setdefault((bidx, acct), []).append(dev)
    for (bidx, acct), ids in devs.items():
        out.setdefault(bidx, []).append(NumberHolder(acct, tuple(dict.fromkeys(ids)), "sim"))
    a = s.accounts
    for acct, bidx in c.execute(select(a.c.id, a.c.mobile_bidx).where(a.c.mobile_bidx.in_(want), a.c.id != account_id)):
        if not any(h.account_id == acct for h in out.get(bidx, ())):
            out.setdefault(bidx, []).append(NumberHolder(acct, (), "mobile"))
    return out


def hardware_holders(c, account_id: str, hardware_id: Optional[str]) -> list[NumberHolder]:
    if not hardware_id:
        return []
    d = s.devices
    by: dict[str, list[str]] = {}
    for acct, dev in c.execute(select(d.c.account_id, d.c.id).where(
            d.c.hardware_id == hardware_id, d.c.status != "revoked", d.c.account_id != account_id)
            .order_by(d.c.created_ts, d.c.id)):
        by.setdefault(acct, []).append(dev)
    return [NumberHolder(acct, tuple(ids), "hardware") for acct, ids in by.items()]


def merge_holders(groups: Iterable[Iterable[NumberHolder]]) -> list[NumberHolder]:
    """One holder per account (device ids united, the first ``via`` kept), in first-seen order."""
    out: dict[str, NumberHolder] = {}
    for g in groups:
        for h in g:
            old = out.get(h.account_id)
            out[h.account_id] = h if old is None else NumberHolder(
                h.account_id, tuple(dict.fromkeys(old.device_ids + h.device_ids)), old.via)
    return list(out.values())


def check_exclusive(c, account_id: str, bidxs: Iterable[str], hardware_id: Optional[str] = None) -> list[NumberHolder]:
    by = holders_by_bidx(c, account_id, bidxs)
    return merge_holders(list(by.values()) + [hardware_holders(c, account_id, hardware_id)])


class SqlNumberNoticeRepo(Base):
    def claim(self, holder_account_id, attempting_account_id, now, window_s) -> bool:
        t = s.number_notices
        key = (t.c.holder_account_id == holder_account_id, t.c.attempting_account_id == attempting_account_id)
        with self.engine.begin() as c:
            if c.execute(update(t).where(*key, t.c.last_ts <= now - window_s).values(last_ts=now)).rowcount == 1:
                return True
            if c.execute(select(t.c.last_ts).where(*key)).first() is not None:
                return False
        try:
            with self.engine.begin() as c:
                c.execute(insert(t).values(holder_account_id=holder_account_id,
                                           attempting_account_id=attempting_account_id, last_ts=now))
        except IntegrityError:
            return False                    # a concurrent claim won (or an account went away)
        return True
