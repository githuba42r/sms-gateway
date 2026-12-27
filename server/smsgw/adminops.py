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
    return "cloud" if a.google_linked else "local"


class UserActions:
    """Account mutations an administrator may perform. Shared by the admin console and the legacy
    approve/reject routes, so every path has the same guards (not yourself, never the last active admin, audit)."""

    def __init__(self, repos, mail, audit=None):
        self._r, self._mail, self._audit = repos, mail, audit

    # ---- user actions ----
    # Every account mutation that could remove an active administrator goes through ONE repository transaction
    # (AccountRepo.guarded_change: serialised on a lock row, last-admin check, write and audit entry together), so
    # two administrators acting on each other at the same instant can never leave zero active admins.
    def _target(self, actor: Account, account_id: str) -> Account:
        a = self._r.accounts.get(account_id)
        if a is None:
            raise AdminError("not_found", 404)
        if a.id == actor.id:
            raise AdminError("cannot_modify_self", 409, "administrators cannot modify their own account here")
        return a

    def _change(self, actor: Account, a: Account, audit_action: str, detail: Optional[str] = None, **kw) -> None:
        entry = self._audit.prepare(actor.id, audit_action, "user", a.id, detail) if self._audit else None
        res = self._r.accounts.guarded_change(a.id, audit=entry, **kw)
        if res == "ok":
            if self._audit:
                self._audit.note(entry)
            return
        if res == "last_admin":
            raise AdminError("last_admin", 409, "cannot remove the last active administrator")
        if res == "not_found":
            raise AdminError("not_found", 404)
        raise AdminError("invalid_state", 409, "the account changed state; reload and try again")

    def block_user(self, actor: Account, account_id: str) -> None:
        a = self._target(actor, account_id)
        if a.status != "active":
            raise AdminError("invalid_state", 409, "only active accounts can be blocked")
        self._change(actor, a, "user.block", action="set_status", new_status="disabled", expected_status="active")

    def unblock_user(self, actor: Account, account_id: str) -> None:
        a = self._target(actor, account_id)
        if a.status != "disabled":
            raise AdminError("invalid_state", 409, "only blocked accounts can be unblocked")
        self._change(actor, a, "user.unblock", action="set_status", new_status="active", expected_status="disabled")

    def approve_user(self, actor: Account, account_id: str) -> None:
        """Approves a pending/unverified signup or re-enables a disabled/rejected account (never an invited one)."""
        a = self._target(actor, account_id)
        if a.status == "invited":
            raise AdminError("invalid_state", 409, "invited accounts are activated by their invitation link")
        self._change(actor, a, "user.approve", action="set_status", new_status="active", expected_status=a.status)

    def reject_user(self, actor: Account, account_id: str) -> None:
        a = self._target(actor, account_id)
        if a.status == "invited":
            raise AdminError("invalid_state", 409, "revoke the invitation instead")
        # never-active accounts are "rejected"; one that was active is "disabled" (its data is real: only
        # "unverified"/never-used "rejected" accounts may ever be displaced or purged)
        was_active = a.status in ("active", "disabled") or a.activated_ts is not None
        self._change(actor, a, "user.reject", action="set_status", new_status="disabled" if was_active else "rejected",
                     expected_status=a.status)

    def set_role(self, actor: Account, account_id: str, role: str) -> None:
        if role not in ("admin", "user"):
            raise AdminError("bad_role", 400)
        a = self._target(actor, account_id)
        self._change(actor, a, "user.role", f"role={role}", action="set_role", new_role=role)

    def delete_user(self, actor: Account, account_id: str, confirm: object) -> Account:
        a = self._target(actor, account_id)
        names = {a.username, a.email} - {None, ""}
        if not isinstance(confirm, str) or confirm not in names:
            raise AdminError("confirmation_required", 422, "type the username (or email) of the account to delete")
        self._change(actor, a, "user.delete", f"username={a.username}", action="delete")
        # FK cascade removed devices, jobs, messages, webhooks, tokens; queued emails to the address go too
        try:
            self._mail.discard_pending_for(a.email)
        except Exception:  # noqa: BLE001  (housekeeping only: the delete itself is done)
            pass
        return a


class AdminOps(UserActions):
    def __init__(self, repos, devsvc: DeviceService, mail, fcm, auth, now, audit=None, links=None):
        super().__init__(repos, mail, audit)
        self._dev, self._fcm, self._auth, self._now = devsvc, fcm, auth, now
        self._links = links            # googlelinks.GoogleLinks: the user detail lists the linked Google accounts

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
            accts = [a for a in accts if ql in a.username.lower() or ql in (a.email or "").lower()
                     or ql in (a.display_name or "").lower()]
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
        out = {"user": self.user(a, stats), "devices": [self.device_view(d) for d in devs],
               "has_password": bool(a.password_hash),
               # a Google-only account of a non-admin cannot get a local password while Google sign-in is required
               "local_password_allowed": bool(a.password_hash) or not (a.google_linked and a.role != "admin" and self._auth.google_required()),
               "last_admin": a.role == "admin" and a.status == "active" and not any(
                   x.role == "admin" and x.status == "active" and x.id != a.id for x in self._r.accounts.list_all())}
        if self._links is not None:
            out["google_accounts"] = self._links.list(a.id)     # email, via, linked / last used (owner ruling 2026-12-26)
        return out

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
                # MMS: server-wide stored attachment ciphertext only (never per user, never names or types)
                "attachment_bytes": self._r.blobs.total_bytes() if self._r.blobs is not None else 0,
                "services": {"fcm": self._fcm.get() is not None, "firebase_auth": self._auth.firebase_ready(),
                             "smtp": bool(self._mail.configured())}}

    def setup_status(self) -> dict:
        from .api import web
        from .setupstatus import build
        return {"items": build(self._r, self._fcm, self._mail, self._auth, lambda: web.firebase_sdk_available())}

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
        self._dev.remove(d)            # best-effort `unpair` doorbell, then revoke + delete (cascades SIMs, jobs, messages, webhooks, tokens)
        return d
