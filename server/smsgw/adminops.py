"""Server-management operations for the admin console: user and device block/unblock/remove, listings, overview.

Deliberately metadata only: nothing here reads message bodies, SIM numbers, webhook URLs/secrets, API-token values or
pairing codes."""
from __future__ import annotations

from typing import Optional

from .db.repos import Account, Device
from .devices import DeviceService
from .invites import user_view

PAGE_SIZE_MAX = 200


class AdminError(Exception):
    def __init__(self, code: str, status: int, detail: Optional[str] = None):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, detail


def account_type(a: Account) -> str:
    return "cloud" if a.external_id else "local"


class AdminOps:
    def __init__(self, repos, devsvc: DeviceService, mail, fcm, auth, now):
        self._r, self._dev, self._mail, self._fcm, self._auth, self._now = repos, devsvc, mail, fcm, auth, now

    # ---- views ----
    def _stats(self, accts: list[Account]) -> dict[str, tuple[int, Optional[int]]]:
        out: dict[str, tuple[int, Optional[int]]] = {}
        for d in self._r.devices.list_all():
            n, last = out.get(d.account_id, (0, None))
            hb = d.last_heartbeat_ts
            out[d.account_id] = (n + 1, hb if last is None or (hb is not None and hb > last) else last)
        return out

    def user(self, a: Account, stats: dict) -> dict:
        n, last = stats.get(a.id, (0, None))
        v = user_view(a)
        v.pop("kind", None)
        v.update(type=account_type(a), device_count=n, last_seen_ts=last)
        return v

    def list_users(self, *, type: Optional[str], status: Optional[str], q: Optional[str], page: int,
                   page_size: int) -> dict:
        if type not in (None, "", "local", "cloud"):
            raise AdminError("bad_type", 400, "type must be local or cloud")
        accts = self._r.accounts.list_all()
        if type:
            accts = [a for a in accts if account_type(a) == type]
        if status:
            accts = [a for a in accts if a.status == status]
        if q:
            ql = q.strip().lower()
            accts = [a for a in accts if ql in a.username.lower() or ql in (a.email or "").lower()]
        stats = self._stats(accts)
        total = len(accts)
        page_size = max(1, min(page_size, PAGE_SIZE_MAX))
        page = max(1, page)
        chunk = accts[(page - 1) * page_size: page * page_size]
        return {"users": [self.user(a, stats) for a in chunk], "total": total, "page": page,
                "page_size": page_size, "smtp_configured": self._mail.configured()}

    def device_view(self, d: Device) -> dict:
        return {"id": d.id, "name": d.name, "status": self._dev.status(d, self._now()),
                "last_heartbeat_ts": d.last_heartbeat_ts, "app_version": d.app_version, "battery": d.battery,
                "sim_count": len(self._r.devices.list_sims(d.id)), "created_ts": d.created_ts}

    def detail(self, account_id: str) -> Optional[dict]:
        a = self._r.accounts.get(account_id)
        if a is None:
            return None
        devs = self._r.devices.list_for_account(a.id)
        stats = {a.id: (len(devs), max((d.last_heartbeat_ts for d in devs if d.last_heartbeat_ts), default=None))}
        return {"user": self.user(a, stats), "devices": [self.device_view(d) for d in devs]}

    def overview(self) -> dict:
        accts = self._r.accounts.list_all()
        users = {"local": 0, "cloud": 0, "pending": 0, "blocked": 0, "invited": 0}
        for a in accts:
            users[account_type(a)] += 1
            if a.status == "pending":
                users["pending"] += 1
            elif a.status == "disabled":
                users["blocked"] += 1
            elif a.status == "invited":
                users["invited"] += 1
        devices = {"online": 0, "stale": 0, "unreachable": 0, "blocked": 0, "other": 0}
        for d in self._r.devices.list_all():
            st = self._dev.status(d, self._now())
            devices[st if st in devices else "other"] += 1
        return {"users": users, "devices": devices, "queued_jobs": self._r.jobs.count_queued(),
                "services": {"fcm": self._fcm.get() is not None, "firebase_auth": self._auth.firebase_ready(),
                             "smtp": bool(self._mail.configured())}}

    # ---- user actions ----
    def _target(self, actor: Account, account_id: str) -> Account:
        a = self._r.accounts.get(account_id)
        if a is None:
            raise AdminError("not_found", 404)
        if a.id == actor.id:
            raise AdminError("cannot_modify_self", 409, "administrators cannot block or delete themselves")
        return a

    def _guard_last_admin(self, a: Account) -> None:
        if a.role == "admin" and a.status == "active" and not any(
                o.role == "admin" and o.status == "active" and o.id != a.id for o in self._r.accounts.list_all()):
            raise AdminError("last_admin", 409, "cannot remove the last active administrator")

    def block_user(self, actor: Account, account_id: str) -> None:
        a = self._target(actor, account_id)
        if a.status != "active":
            raise AdminError("invalid_state", 409, "only active accounts can be blocked")
        self._guard_last_admin(a)
        self._r.accounts.set_status(a.id, "disabled")

    def unblock_user(self, actor: Account, account_id: str) -> None:
        a = self._target(actor, account_id)
        if a.status != "disabled":
            raise AdminError("invalid_state", 409, "only blocked accounts can be unblocked")
        self._r.accounts.set_status(a.id, "active")

    def delete_user(self, actor: Account, account_id: str, confirm: object) -> Account:
        a = self._target(actor, account_id)
        names = {a.username, a.email} - {None, ""}
        if not isinstance(confirm, str) or confirm not in names:
            raise AdminError("confirmation_required", 422, "type the username (or email) of the account to delete")
        self._guard_last_admin(a)
        self._r.accounts.delete(a.id)
        return a

    # ---- device actions ----
    def _device(self, device_id: str) -> Device:
        d = self._r.devices.get(device_id)
        if d is None:
            raise AdminError("not_found", 404)
        return d

    def block_device(self, device_id: str) -> Device:
        d = self._device(device_id)
        if not self._dev.block(d):
            raise AdminError("invalid_state", 409, "the device cannot be blocked in its current state")
        return d

    def unblock_device(self, device_id: str) -> Device:
        d = self._device(device_id)
        if not self._dev.unblock(d):
            raise AdminError("invalid_state", 409, "the device is not blocked")
        return d

    def remove_device(self, device_id: str, confirm: object) -> Device:
        d = self._device(device_id)
        if not isinstance(confirm, str) or confirm != d.name:
            raise AdminError("confirmation_required", 422, "type the device name to remove it")
        self._dev.unpair(d)            # revokes, clears the default, fails queued jobs
        self._r.devices.delete(d.id)   # cascades SIMs, jobs, messages, webhooks and tokens bound to it
        return d
