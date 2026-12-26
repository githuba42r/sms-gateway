"""Accounts, devices (+SIMs) and settings repositories."""
from __future__ import annotations

import dataclasses
from typing import Optional, Sequence

from sqlalchemy.exc import IntegrityError
from sqlalchemy import delete, exists, false, func, insert, or_, select, update

from . import schema as s
from .repos import KEEP, Account, AuditEntry, Conflict, Device, EmailTaken, NumberConflict, PairingSpent, Sim
from .sql_common import Base, new_id, now_s, to_entity, to_values
from .sql_google import insert_link
from .sql_numbers import check_exclusive, ensure_number_lock, holders_by_bidx, take_number_lock


class _Rollback(Exception):
    """Internal: undo the whole transaction (a conditional step found nothing to do)."""


class SqlAccountRepo(Base):
    def create(self, username, *, role="user", status="pending", password_hash=None, now=None, email=None,
               email_verified=False, google_link=None) -> Account:
        """``google_link`` (its account_id is set here) is inserted in the same transaction: Conflict, nothing written, when the
        username, the email or the Google uid is taken."""
        norm = email.strip().lower() if email else None
        created = now if now is not None else now_s()
        a = Account(id=new_id(), username=username, role=role, status=status, password_hash=password_hash,
                    created_ts=created, activated_ts=created if status == "active" else None,
                    email=email.strip() if email else None, email_norm=norm,
                    email_verified=bool(email_verified), google_link_count=1 if google_link is not None else 0)
        t = s.accounts
        clash = t.c.username == username
        if norm is not None:
            clash = clash | (t.c.email_norm == norm)
        try:
            with self.engine.begin() as c:
                c.execute(insert(t).values(**to_values(a, t)))
                if google_link is not None:
                    insert_link(c, dataclasses.replace(google_link, account_id=a.id))
        except IntegrityError as e:
            with self.engine.connect() as c:
                if c.execute(select(t.c.id).where(clash)).first() is None:
                    raise
            # tell an email clash apart (callers answer it generically) unless the username clashed too
            if norm is not None and self._one(Account, self._q().where(t.c.username == username)) is None:
                raise EmailTaken("email") from None
            raise Conflict(str(e.orig)) from e
        return a

    @staticmethod
    def _q():
        """SELECT of the account columns plus the number of linked Google accounts (``Account.google_link_count``)."""
        g = s.google_links
        n = (select(func.count()).select_from(g).where(g.c.account_id == s.accounts.c.id)
             .correlate(s.accounts).scalar_subquery().label("google_link_count"))
        return select(s.accounts, n)

    def get(self, account_id):
        return self._one(Account, self._q().where(s.accounts.c.id == account_id))

    def by_username(self, username):
        return self._one(Account, self._q().where(s.accounts.c.username == username))

    def by_google_uid(self, uid):
        g = s.google_links
        return self._one(Account, self._q().where(s.accounts.c.id.in_(select(g.c.account_id).where(g.c.uid == uid))))

    def by_email(self, email):
        return self._one(Account, self._q().where(s.accounts.c.email_norm == email.strip().lower()))

    def set_email(self, account_id, email, *, verified):
        t = s.accounts
        norm = email.strip().lower()
        try:
            self._insert(update(t).where(t.c.id == account_id).values(
                email=email.strip(), email_norm=norm, email_verified=bool(verified)),
                select(t.c.id).where(t.c.email_norm == norm, t.c.id != account_id))
        except Conflict:
            raise EmailTaken("email") from None

    def update_profile(self, account_id, *, display_name=KEEP, username=KEEP, email=KEEP) -> bool:
        """The current email is read in the same transaction (MySQL evaluates SET assignments left to right, so a CASE on the
        old email_norm in the UPDATE itself is not portable)."""
        t = s.accounts
        vals: dict = {}
        if display_name is not KEEP:
            vals["display_name"] = display_name
        if username is not KEEP:
            vals["username"] = username
        norm = email.strip().lower() if isinstance(email, str) else None
        try:
            with self.engine.begin() as c:
                row = c.execute(select(t.c.email_norm).where(t.c.id == account_id)).first()
                if row is None:
                    return False
                if email is None:
                    vals.update(email=None, email_norm=None, email_verified=False)
                elif norm is not None and norm != row[0]:
                    vals.update(email=email.strip(), email_norm=norm, email_verified=False)
                elif norm is not None:
                    vals["email"] = email.strip()                  # same address (maybe other case): verified flag stays
                if vals:
                    c.execute(update(t).where(t.c.id == account_id).values(**vals))
        except IntegrityError as e:
            with self.engine.connect() as c:
                if "username" in vals and c.execute(select(t.c.id).where(
                        t.c.username == username, t.c.id != account_id)).first() is not None:
                    raise Conflict("username") from e
                if norm is not None and c.execute(select(t.c.id).where(
                        t.c.email_norm == norm, t.c.id != account_id)).first() is not None:
                    raise EmailTaken("email") from None
            raise
        return True

    def set_status_if(self, account_id, expected, new) -> bool:
        t = s.accounts
        vals = {"status": new}
        if new == "active":
            vals["activated_ts"] = func.coalesce(t.c.activated_ts, now_s())
        return self._exec(update(t).where(t.c.id == account_id, t.c.status == expected).values(**vals)) == 1

    def delete_if_status(self, account_id, status) -> bool:
        t = s.accounts
        return self._exec(delete(t).where(t.c.id == account_id, t.c.status == status)) == 1

    @staticmethod
    def _never_used():
        """SQL guard shared by displacement and purge: never active and owning nothing."""
        t = s.accounts
        return [t.c.activated_ts.is_(None)] + [
            ~exists().where(tbl.c.account_id == t.c.id)
            for tbl in (s.devices, s.jobs, s.messages, s.webhooks, s.api_tokens)]

    def reclaim_email(self, email_norm, statuses, created_before) -> bool:
        t = s.accounts
        allowed = sorted(set(statuses) & {"unverified", "rejected"})
        if not allowed:
            return False
        with self.engine.begin() as c:
            ids = [r[0] for r in c.execute(select(t.c.id).where(
                t.c.email_norm == email_norm, t.c.status.in_(allowed), t.c.created_ts <= created_before,
                *self._never_used()))]
            for i in ids:
                c.execute(delete(s.account_tokens).where(s.account_tokens.c.account_id == i))
                c.execute(delete(t).where(t.c.id == i, t.c.status.in_(allowed), *self._never_used()))
        return bool(ids)

    def purge_stale(self, unverified_before) -> tuple[int, int]:
        t = s.accounts
        with self.engine.begin() as c:
            ids = [r[0] for r in c.execute(select(t.c.id).where(
                t.c.status == "unverified", t.c.created_ts <= unverified_before, *self._never_used()))]
            for i in ids:
                c.execute(delete(s.account_tokens).where(s.account_tokens.c.account_id == i))
                c.execute(delete(t).where(t.c.id == i, t.c.status == "unverified", *self._never_used()))
            cleared = c.execute(update(t).where(t.c.status == "rejected", t.c.email_norm.is_not(None),
                                                *self._never_used())
                                .values(email=None, email_norm=None, email_verified=False)).rowcount
        return len(ids), cleared

    def activate_invited(self, account_id, *, password_hash, email_verified, google_link=None) -> bool:
        t = s.accounts
        vals = {"status": "active", "email_verified": bool(email_verified),
                "activated_ts": func.coalesce(t.c.activated_ts, now_s())}
        if password_hash is not None:
            vals["password_hash"] = password_hash
        with self.engine.begin() as c:
            if c.execute(update(t).where(t.c.id == account_id, t.c.status == "invited").values(**vals)).rowcount != 1:
                return False
            if google_link is not None:
                insert_link(c, dataclasses.replace(google_link, account_id=account_id))    # Conflict: all rolled back
        return True

    def list_pending(self):
        return self._all(Account, self._q().where(s.accounts.c.status == "pending")
                         .order_by(s.accounts.c.created_ts, s.accounts.c.id))

    def list_all(self):
        return self._all(Account, self._q().order_by(s.accounts.c.created_ts, s.accounts.c.id))

    def delete(self, account_id) -> bool:
        return self._exec(delete(s.accounts).where(s.accounts.c.id == account_id)) == 1

    # ---- phone sign-in ----
    def set_mobile(self, account_id, mobile_enc, mobile_bidx):
        """Task 74b: NumberConflict (nothing written) when another account holds the number as a SIM of a non-revoked device
        or as its mobile field; checked under the number lock in the same transaction. The unique index stays the backstop."""
        t = s.accounts
        dup = select(t.c.id).where(t.c.mobile_bidx == mobile_bidx, t.c.id != account_id) if mobile_bidx else None
        if mobile_bidx:
            ensure_number_lock(self.engine)
        try:
            with self.engine.begin() as c:
                if mobile_bidx:
                    take_number_lock(c)
                    holders = check_exclusive(c, account_id, [mobile_bidx])
                    if holders:
                        raise NumberConflict(holders)
                c.execute(update(t).where(t.c.id == account_id).values(mobile_enc=mobile_enc, mobile_bidx=mobile_bidx))
        except IntegrityError as e:
            if dup is not None:
                with self.engine.connect() as c:
                    if c.execute(dup).first() is not None:
                        raise Conflict(str(e.orig)) from e
            raise

    def ids_by_mobile_bidx(self, bidx):
        with self.engine.connect() as c:
            return [r[0] for r in c.execute(select(s.accounts.c.id).where(s.accounts.c.mobile_bidx == bidx))]

    def ids_by_sim_bidx(self, bidx):
        d = s.devices
        with self.engine.connect() as c:
            return sorted({r[0] for r in c.execute(
                select(d.c.account_id).select_from(s.sims.join(d, d.c.id == s.sims.c.device_id))
                .where(s.sims.c.login_bidx == bidx, d.c.status != "revoked"))})

    def set_phone_auth_suspended(self, account_id, until):
        self._set(account_id, phone_auth_suspended_until=until)

    def count(self) -> int:
        with self.engine.connect() as c:
            return c.execute(select(func.count()).select_from(s.accounts)).scalar_one()

    def _set(self, account_id, **values):
        self._exec(update(s.accounts).where(s.accounts.c.id == account_id).values(**values))

    def set_status(self, account_id, status):
        t = s.accounts
        if status == "active":      # remember that the account was ever active (never overwritten)
            self._set(account_id, status=status, activated_ts=func.coalesce(t.c.activated_ts, now_s()))
        else:
            self._set(account_id, status=status)
    def set_role(self, account_id, role): self._set(account_id, role=role)

    ADMIN_LOCK_KEY = "admin_mutation_lock"

    def _ensure_admin_lock(self) -> None:
        t = s.settings
        with self.engine.connect() as c:
            if c.execute(select(t.c.key).where(t.c.key == self.ADMIN_LOCK_KEY)).first() is not None:
                return
        try:
            self._insert(insert(t).values(key=self.ADMIN_LOCK_KEY, value="0"),
                         select(t.c.key).where(t.c.key == self.ADMIN_LOCK_KEY))
        except Conflict:
            pass

    def guarded_change(self, account_id, *, action, new_status=None, new_role=None, expected_status=None,
                       audit=None) -> str:
        """Serialised on a lock ROW (a conditional UPDATE alone is not enough: under READ COMMITTED / snapshot
        isolation two admins changing two DIFFERENT admin rows both see the other as active - write skew). The first
        statement of the transaction writes the lock row, which holds the row (SQLite: database) write lock until
        commit, so the count below always sees every earlier committed mutation."""
        t = s.accounts
        self._ensure_admin_lock()
        with self.engine.begin() as c:
            c.execute(update(s.settings).where(s.settings.c.key == self.ADMIN_LOCK_KEY).values(value=new_id()))
            row = c.execute(select(t.c.role, t.c.status).where(t.c.id == account_id)).first()
            if row is None:
                return "not_found"
            role, status = row
            if expected_status is not None and status != expected_status:
                return "state"
            after_role = new_role if action == "set_role" else role
            after_status = new_status if action == "set_status" else status
            gone = action == "delete"
            if role == "admin" and status == "active" and (gone or after_role != "admin" or after_status != "active"):
                others = c.execute(select(func.count()).select_from(t).where(
                    t.c.role == "admin", t.c.status == "active", t.c.id != account_id)).scalar_one()
                if others == 0:
                    return "last_admin"
            if action == "delete":
                n = c.execute(delete(t).where(t.c.id == account_id)).rowcount
            else:
                vals: dict = {}
                if action == "set_status":
                    vals["status"] = new_status
                    if new_status == "active":
                        vals["activated_ts"] = func.coalesce(t.c.activated_ts, now_s())
                else:
                    vals["role"] = new_role
                n = c.execute(update(t).where(t.c.id == account_id).values(**vals)).rowcount
            if n != 1:
                return "not_found"
            if audit is not None:
                c.execute(insert(s.audit_log).values(**to_values(audit, s.audit_log)))
        return "ok"
    def set_password_hash(self, account_id, password_hash): self._set(account_id, password_hash=password_hash)

    def bump_session_epoch(self, account_id) -> int:
        t = s.accounts
        with self.engine.begin() as c:
            c.execute(update(t).where(t.c.id == account_id).values(session_epoch=t.c.session_epoch + 1))
            return int(c.execute(select(t.c.session_epoch).where(t.c.id == account_id)).scalar_one_or_none() or 0)
    def set_default_device(self, account_id, device_id): self._set(account_id, default_device_id=device_id)

    def swap_default_device(self, account_id, expected, new):
        t = s.accounts
        with self.engine.begin() as c:
            return c.execute(update(t).where(t.c.id == account_id, t.c.default_device_id == expected)
                             .values(default_device_id=new)).rowcount == 1
    def set_locked_until(self, account_id, ts): self._set(account_id, locked_until=ts)
    def reset_failed_logins(self, account_id): self._set(account_id, failed_logins=0)

    def begin_totp(self, account_id, secret_enc):
        self._set(account_id, totp_secret_enc=secret_enc, totp_enabled=False,
                  totp_last_step=None, recovery_hashes=None)

    def enable_totp(self, account_id, *, expected_secret_enc, last_step, recovery_hashes) -> bool:
        t = s.accounts
        return self._exec(update(t).where(
            t.c.id == account_id, t.c.totp_enabled == false(), t.c.totp_secret_enc == expected_secret_enc
        ).values(totp_enabled=True, totp_last_step=last_step, recovery_hashes=recovery_hashes)) == 1

    def disable_totp(self, account_id):
        self._set(account_id, totp_enabled=False, totp_secret_enc=None, totp_last_step=None,
                  recovery_hashes=None)

    def advance_totp_step(self, account_id, step) -> bool:
        t = s.accounts
        return self._exec(update(t).where(
            t.c.id == account_id, or_(t.c.totp_last_step.is_(None), t.c.totp_last_step < step)
        ).values(totp_last_step=step)) == 1

    def replace_recovery_hashes(self, account_id, expected, new) -> bool:
        t = s.accounts
        cond = t.c.recovery_hashes.is_(None) if expected is None else t.c.recovery_hashes == expected
        return self._exec(update(t).where(t.c.id == account_id, cond).values(recovery_hashes=new)) == 1

    def reserve_login_attempt(self, account_id, now, max_failures, lockout_s) -> bool:
        t = s.accounts
        with self.engine.begin() as c:
            c.execute(update(t).where(t.c.id == account_id, t.c.locked_until.is_not(None),
                                      t.c.locked_until <= now).values(locked_until=None, failed_logins=0))
            n = c.execute(update(t).where(t.c.id == account_id, t.c.locked_until.is_(None),
                                          t.c.failed_logins < max_failures)
                          .values(failed_logins=t.c.failed_logins + 1)).rowcount
            if n != 1:
                return False
            count = c.execute(select(t.c.failed_logins).where(t.c.id == account_id)).scalar_one()
            if count >= max_failures:
                c.execute(update(t).where(t.c.id == account_id, t.c.locked_until.is_(None))
                          .values(locked_until=now + lockout_s))
        return True

    def release_login_attempt(self, account_id, max_failures):
        t = s.accounts
        with self.engine.begin() as c:
            c.execute(update(t).where(t.c.id == account_id, t.c.failed_logins > 0)
                      .values(failed_logins=t.c.failed_logins - 1))
            c.execute(update(t).where(t.c.id == account_id, t.c.failed_logins < max_failures,
                                      t.c.locked_until.is_not(None)).values(locked_until=None))

    def clear_login_failures(self, account_id):
        self._set(account_id, failed_logins=0, locked_until=None)

    def record_failed_login(self, account_id) -> int:
        t = s.accounts
        with self.engine.begin() as c:
            c.execute(update(t).where(t.c.id == account_id).values(failed_logins=t.c.failed_logins + 1))
            return c.execute(select(t.c.failed_logins).where(t.c.id == account_id)).scalar_one_or_none() or 0


class SqlDeviceRepo(Base):
    @staticmethod
    def _lock_account(c, account_id):
        """Serialises first-device registrations per account (row lock held until commit). Without it two
        transactions that both inserted a device would deadlock on the account row on MariaDB (FK shared lock vs UPDATE)."""
        c.execute(select(s.accounts.c.id).where(s.accounts.c.id == account_id).with_for_update())

    @staticmethod
    def _claim_default(c, device_id, account_id):
        """First-device rule, inside the caller's transaction: the single conditional UPDATE only matches while the
        account has no default AND no other device row, so concurrent first registrations end with exactly one default."""
        a, d = s.accounts, s.devices
        other = select(func.count()).select_from(d).where(d.c.account_id == account_id, d.c.id != device_id)
        c.execute(update(a).where(a.c.id == account_id, a.c.default_device_id.is_(None),
                                  other.scalar_subquery() == 0).values(default_device_id=device_id))

    @staticmethod
    def _record_pairing(c, pairing_id, device_id, repaired):
        if pairing_id:
            p = s.pairing_tokens
            c.execute(update(p).where(p.c.id == pairing_id).values(device_id=device_id, repaired=repaired))

    @staticmethod
    def _consume(c, pairing_id, now):
        p = s.pairing_tokens
        if not c.execute(update(p).where(p.c.id == pairing_id, p.c.used.is_(False), p.c.expires_ts > now)
                         .values(used=True)).rowcount:
            raise PairingSpent("pairing token used or expired")

    def _exclusive(self, c, account_id, sims, hardware_id):
        """Task 74b: inside the caller's transaction, AFTER take_number_lock (the first statement)."""
        holders = check_exclusive(c, account_id, [x.login_bidx for x in sims if x.login_bidx], hardware_id)
        if holders:
            raise NumberConflict(holders)

    def create(self, device: Device, sims: Sequence[Sim] = (), *, claim_default: bool = False,
               pairing_id=None, consume_at=None, exclusive=False) -> Device:
        if exclusive:
            ensure_number_lock(self.engine)
        try:
            with self.engine.begin() as c:
                if exclusive:
                    take_number_lock(c)
                if claim_default:
                    self._lock_account(c, device.account_id)
                if exclusive:
                    self._exclusive(c, device.account_id, sims, device.hardware_id)
                if consume_at is not None:
                    self._consume(c, pairing_id, consume_at)
                c.execute(insert(s.devices).values(**to_values(device, s.devices)))
                self._write_sims(c, device.id, sims)
                if claim_default:
                    self._claim_default(c, device.id, device.account_id)
                self._record_pairing(c, pairing_id, device.id, False)
        except IntegrityError as e:
            if device.hardware_id is not None and self.by_hardware_id(device.account_id, device.hardware_id):
                raise Conflict(str(e.orig)) from e
            raise
        return device

    def by_hardware_id(self, account_id, hardware_id):
        return self._one(Device, select(s.devices).where(s.devices.c.account_id == account_id,
                                                         s.devices.c.hardware_id == hardware_id))

    def repair(self, device_id, values, sims, now, *, claim_default_for=None, pairing_id=None, consume_at=None,
               exclusive_for=None):
        t = s.devices
        if exclusive_for:
            ensure_number_lock(self.engine)
        try:
            with self.engine.begin() as c:
                if exclusive_for:
                    take_number_lock(c)
                if claim_default_for:       # the lock comes BEFORE any read of devices (no REPEATABLE READ snapshot yet)
                    self._lock_account(c, claim_default_for)
                if exclusive_for:
                    hw = c.execute(select(t.c.hardware_id).where(t.c.id == device_id)).scalar_one_or_none()
                    self._exclusive(c, exclusive_for, sims, hw)
                if consume_at is not None:
                    self._consume(c, pairing_id, consume_at)
                r = c.execute(update(t).where(t.c.id == device_id, t.c.status != "blocked").values(**values))
                if not r.rowcount:
                    raise _Rollback()           # blocked or deleted meanwhile: the token stays unspent too
                self._repair_rest(c, device_id, sims, now, claim_default_for, pairing_id)
        except _Rollback:
            return False
        return True

    def _repair_rest(self, c, device_id, sims, now, claim_default_for, pairing_id):
        if claim_default_for:
            self._claim_default(c, device_id, claim_default_for)
        c.execute(delete(s.sims).where(s.sims.c.device_id == device_id))
        self._write_sims(c, device_id, sims)
        j = s.jobs
        for old, new in (("queued", "failed"), ("leased", "unknown")):
            c.execute(update(j).where(j.c.device_id == device_id, j.c.state == old)
                      .values(state=new, updated_ts=now, failure_reason="device_repaired"))
        self._record_pairing(c, pairing_id, device_id, True)

    @staticmethod
    def _write_sims(c, device_id, sims):
        for sim in sims:
            c.execute(insert(s.sims).values(id=new_id(), **to_values(sim, s.sims) | {"device_id": device_id}))

    def get(self, device_id):
        return self._one(Device, select(s.devices).where(s.devices.c.id == device_id))

    def by_auth_hash(self, device_auth_hash):
        return self._one(Device, select(s.devices).where(s.devices.c.device_auth_hash == device_auth_hash))

    def list_for_account(self, account_id):
        return self._all(Device, select(s.devices).where(s.devices.c.account_id == account_id)
                         .order_by(s.devices.c.created_ts, s.devices.c.id))

    def list_all(self):
        return self._all(Device, select(s.devices).order_by(s.devices.c.created_ts, s.devices.c.id))

    def list_by_status(self, status):
        return self._all(Device, select(s.devices).where(s.devices.c.status == status)
                         .order_by(s.devices.c.created_ts, s.devices.c.id))

    def _set(self, device_id, **values):
        if values:
            self._exec(update(s.devices).where(s.devices.c.id == device_id).values(**values))

    def update_status(self, device_id, status): self._set(device_id, status=status)
    def update_fcm_token(self, device_id, fcm_token): self._set(device_id, fcm_token=fcm_token)

    def transition(self, device_id, expect, new, *, now=None, fail_queued=None, token_is=None, values=None):
        """Task 39: ONE transaction. ``UPDATE devices SET status=new (+values) WHERE id AND status IN expect`` (every
        status when ``expect`` is None) ``[AND fcm_token = token_is]``; when it matched and ``fail_queued`` is set, the
        device's queued jobs become ``failed`` with that reason in the same transaction. The device row lock taken by
        the UPDATE serialises it against ``SqlJobRepo.create_if_device_active``, so no job can be left queued behind a
        status change. None = the compare-and-swap lost (nothing written); else the ids of the jobs failed."""
        t, j = s.devices, s.jobs
        cond = [t.c.id == device_id]
        if expect is not None:
            cond.append(t.c.status.in_(tuple(expect)))
        if token_is is not None:
            cond.append(t.c.fcm_token == token_is)
        with self.engine.begin() as c:
            if not c.execute(update(t).where(*cond).values(status=new, **(values or {}))).rowcount:
                return None
            if not fail_queued:
                return []
            ids = [r[0] for r in c.execute(select(j.c.id).where(j.c.device_id == device_id, j.c.state == "queued")
                                           .order_by(j.c.created_ts, j.c.id).with_for_update())]
            if ids:
                c.execute(update(j).where(j.c.id.in_(ids), j.c.state == "queued")
                          .values(state="failed", updated_ts=now, failure_reason=fail_queued))
            return ids

    # states in which a device must never be (re)activated or have a token written by a device-initiated call
    _NO_REPAIR = ("revoked", "blocked", "disabled", "pending")

    def update_fcm_token_if_usable(self, device_id, fcm_token):
        r = self.repair_fcm_token(device_id, fcm_token)
        return None if r is None else r[0]

    def repair_fcm_token(self, device_id, fcm_token):
        """Repair write, atomic against a concurrent block/unpair. None = refused (device is revoked/blocked/disabled/
        pending or gone: nothing written). Else (restored, row): restored True = the device was ``unregistered`` and is
        now ``active`` (offline flag re-armed), False = token stored, status untouched; ``row`` is the device as this
        transaction left it (read before commit, under the row lock the UPDATE took), so a reply built from it never
        shows a status a later transaction set. Up to three conditional single-row UPDATEs in one transaction; each
        re-checks the status itself, so no interleaving can write a token to, or activate, a terminal device."""
        t = s.devices
        with self.engine.begin() as c:
            def row():
                r = c.execute(select(t).where(t.c.id == device_id)).first()
                return to_entity(Device, r) if r is not None else None
            r = c.execute(update(t).where(t.c.id == device_id, t.c.status == "unregistered")
                          .values(fcm_token=fcm_token, status="active", offline_notified=False))
            if r.rowcount:
                return True, row()
            r = c.execute(update(t).where(t.c.id == device_id,
                                          t.c.status.notin_(self._NO_REPAIR + ("unregistered",)))
                          .values(fcm_token=fcm_token))
            if r.rowcount:
                return False, row()
            # lost a race to a doorbell UNREGISTERED between the two statements: the first one now matches
            r = c.execute(update(t).where(t.c.id == device_id, t.c.status == "unregistered")
                          .values(fcm_token=fcm_token, status="active", offline_notified=False))
            return (True, row()) if r.rowcount else None

    def mark_unregistered_if_token(self, device_id, sent_token):
        """FCM said ``sent_token`` is gone: flag the device only if that is still its token and it is not in a
        terminal state (compare-and-swap; a repair that landed meanwhile wins). See ``mark_unregistered_and_fail``."""
        return self.mark_unregistered_and_fail(device_id, sent_token, None, None) is not None

    def mark_unregistered_and_fail(self, device_id, sent_token, now, reason):
        """The CAS above and (``reason`` set) the failure of the device's queued jobs in ONE transaction."""
        return self.transition(device_id, ("active", "unreachable"), "unregistered", now=now, fail_queued=reason,
                               token_is=sent_token)

    def update_heartbeat(self, device_id, ts, *, interval_s=None, battery=None, network=None,
                         app_version=None, unrestricted_battery=None, caps=None):
        # a heartbeat also re-arms the one-shot offline notification
        vals = {"last_heartbeat_ts": ts, "offline_notified": False,
                "heartbeat_interval_s": interval_s, "battery": battery,
                "network": network, "app_version": app_version,
                "unrestricted_battery": unrestricted_battery, "caps": caps}
        self._set(device_id, **{k: v for k, v in vals.items() if v is not None})

    def rename(self, device_id, name): self._set(device_id, name=name)
    def mark_unreachable(self, device_id, probe_ts):
        t = s.devices
        return bool(self._exec(update(t).where(
            t.c.id == device_id, t.c.status == "active", t.c.probe_sent_ts == probe_ts,
            or_(t.c.last_heartbeat_ts.is_(None), t.c.last_heartbeat_ts <= probe_ts)
        ).values(status="unreachable")))

    def record_probe(self, device_id, ts): self._set(device_id, probe_sent_ts=ts)
    def set_offline_notified(self, device_id, notified): self._set(device_id, offline_notified=notified)

    def replace_sims(self, device_id, sims, account_id=None):
        guard = account_id is not None and any(x.login_bidx for x in sims)
        if guard:
            ensure_number_lock(self.engine)
        withheld = []
        with self.engine.begin() as c:
            if guard:
                take_number_lock(c)
                held = holders_by_bidx(c, account_id, [x.login_bidx for x in sims])
                rows = []
                for x in sims:
                    if x.login_bidx in held:
                        withheld.append((x.subscription_id, tuple(held[x.login_bidx])))
                        x = dataclasses.replace(x, number_enc=None, login_bidx=None)
                    rows.append(x)
                sims = rows
            c.execute(delete(s.sims).where(s.sims.c.device_id == device_id))
            self._write_sims(c, device_id, sims)
        return withheld

    def set_number_alert(self, device_ids, ts):
        ids = list(device_ids)
        if ids:
            self._exec(update(s.devices).where(s.devices.c.id.in_(ids)).values(number_alert_ts=ts))

    def clear_number_alert(self, device_id):
        t = s.devices
        return self._exec(update(t).where(t.c.id == device_id, t.c.number_alert_ts.is_not(None))
                          .values(number_alert_ts=None)) == 1

    def list_sims(self, device_id):
        return self._all(Sim, select(s.sims).where(s.sims.c.device_id == device_id)
                         .order_by(s.sims.c.subscription_id))

    def set_default_sim(self, device_id, subscription_id):
        with self.engine.begin() as c:
            c.execute(update(s.sims).where(s.sims.c.device_id == device_id)
                      .values(is_default=(s.sims.c.subscription_id == subscription_id)
                              if subscription_id is not None else False))
            c.execute(update(s.devices).where(s.devices.c.id == device_id).values(default_sim=subscription_id))

    def delete(self, device_id):
        from .sql_attachments import blob_ids_where, drop_unreferenced_blobs
        with self.engine.begin() as c:           # MMS: the device's attachment rows cascade, their blobs go in the same tx
            blobs = blob_ids_where(c, s.attachments.c.device_id == device_id)
            c.execute(delete(s.devices).where(s.devices.c.id == device_id))
            drop_unreferenced_blobs(c, blobs)


class SqlSettingsRepo(Base):
    def get(self, key, default=None):
        with self.engine.connect() as c:
            v = c.execute(select(s.settings.c.value).where(s.settings.c.key == key)).scalar_one_or_none()
        return default if v is None else v

    def set(self, key, value):
        t = s.settings
        if self._exec(update(t).where(t.c.key == key).values(value=value)):
            return
        try:
            self._insert(insert(t).values(key=key, value=value), select(t.c.key).where(t.c.key == key))
        except Conflict:  # lost an insert race; the row exists now
            self._exec(update(t).where(t.c.key == key).values(value=value))

    def set_if_absent(self, key, value):
        t = s.settings
        try:
            self._insert(insert(t).values(key=key, value=value), select(t.c.key).where(t.c.key == key))
        except Conflict:
            return False
        return True

    def compare_and_set(self, key, expected, value):
        """Atomic: set ``value`` only if the current value is ``expected`` (None = absent)."""
        t = s.settings
        if expected is None:
            return self.set_if_absent(key, value)
        return self._exec(update(t).where(t.c.key == key, t.c.value == expected).values(value=value)) == 1

    def delete(self, key):
        self._exec(delete(s.settings).where(s.settings.c.key == key))

    def all(self):
        with self.engine.connect() as c:
            return {r.key: r.value for r in c.execute(select(s.settings))}


class SqlAuditRepo(Base):
    def add(self, entry) -> None:
        self._exec(insert(s.audit_log).values(**to_values(entry, s.audit_log)))

    def list(self, *, limit=200, action=None, actor_id=None, target_type=None):
        t = s.audit_log
        q = select(t).order_by(t.c.ts.desc(), t.c.id.desc()).limit(max(1, min(int(limit), 1000)))
        for col, val in ((t.c.action, action), (t.c.actor_id, actor_id), (t.c.target_type, target_type)):
            if val:
                q = q.where(col == val)
        return self._all(AuditEntry, q)
