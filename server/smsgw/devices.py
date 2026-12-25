"""Device liveness (heartbeat, probe, offline detection) and device management."""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .accountdisplay import account_display
from .db.repos import Device, Sim
from .fcm import FcmResult
from .loginindex import sim_login_bidx
from .mms import device_caps
from .pairing import FCM_TOKEN_RE, MAX_SIMS, token_shape, valid_fcm_token  # noqa: F401  (FCM_TOKEN_RE re-exported)

log = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 60
REMOVE_PUSH_TIMEOUT_S = 5.0     # the best-effort `unpair` doorbell never holds a removal longer than this
MIN_INTERVAL_S, MAX_INTERVAL_S = 60, 86400
_STORED_TERMINAL = ("revoked", "unregistered", "unreachable", "blocked")
# every stored status an admin block may start from (all but blocked/revoked)
BLOCKABLE = ("active", "unreachable", "unregistered", "disabled", "pending")


class DeviceError(Exception):
    def __init__(self, code: str, detail: str | None = None, status: int = 400):
        super().__init__(code)
        self.code, self.detail, self.status = code, detail, status


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class DeviceService:
    def __init__(self, repos, crypto, settings, events, bell, now: Callable[[], float], audit=None, *, live=None):
        self._r, self._crypto, self._settings = repos, crypto, settings
        self._events, self._bell, self._now = events, bell, now
        self._audit = audit
        self._live = live          # LiveHub (Task 48) or None
        self.conflicts = None      # NumberConflictService (Task 74b), attached by create_app

    # ---- live updates (published after the write; never raise) ----
    def publish_updated(self, device_id: Optional[str]) -> None:
        """device.updated: the same view GET /api/v1/devices returns (computed only when the account has a listener)."""
        if self._live is None or not device_id:
            return
        try:
            d = self._r.devices.get(device_id)
            if d is None:
                return

            def payload():
                fresh = self._r.devices.get(device_id)
                acct = self._r.accounts.get(fresh.account_id) if fresh else None
                return self.view(fresh, acct.default_device_id if acct else None) if fresh else None
            self._live.publish(d.account_id, "device.updated", payload, d.id)
        except Exception as e:  # noqa: BLE001
            log.error("devices: live update failed: %s", e.__class__.__name__)

    def publish_account(self, account_id: str) -> None:
        """Every device of the account (the default-device flag moves between them)."""
        if self._live is None:
            return
        try:
            for d in self._r.devices.list_for_account(account_id):
                self.publish_updated(d.id)
        except Exception as e:  # noqa: BLE001
            log.error("devices: live update failed: %s", e.__class__.__name__)

    # ---- status ----
    def _interval(self, device: Device) -> int:
        return device.heartbeat_interval_s or self._settings.heartbeat_default_s

    def status(self, device: Device, now: float) -> str:
        if device.status in _STORED_TERMINAL:
            return device.status
        hb = device.last_heartbeat_ts
        if hb is not None and now - hb <= 2 * self._interval(device):
            return "online"
        return "stale"

    # ---- heartbeat ----
    def heartbeat(self, device: Device, body: dict) -> dict:
        battery, network = body.get("battery"), body.get("network")
        app_version, unres = body.get("app_version"), body.get("unrestricted_battery")
        interval = body.get("interval_s")
        if battery is not None and not (_int(battery) and 0 <= battery <= 100):
            raise DeviceError("bad_request", "battery must be an integer 0..100")
        for name, v in (("network", network), ("app_version", app_version)):
            if v is not None and not (isinstance(v, str) and len(v) <= 32):
                raise DeviceError("bad_request", f"{name} must be a string up to 32 chars")
        if unres is not None and not isinstance(unres, bool):
            raise DeviceError("bad_request", "unrestricted_battery must be boolean")
        if interval is not None and not (_int(interval) and MIN_INTERVAL_S <= interval <= MAX_INTERVAL_S):
            raise DeviceError("bad_request", f"interval_s must be {MIN_INTERVAL_S}..{MAX_INTERVAL_S}")
        sims = self._parse_sims(body["sims"]) if "sims" in body else None
        try:                         # MMS (spec §3.5): caps (absent = unchanged) and each SIM's carrier MMS size limit
            from .mms import parse_caps, parse_mms_limits
            caps, limits = parse_caps(body.get("caps")), parse_mms_limits(body.get("sims"))
        except ValueError as e:
            raise DeviceError("bad_request", str(e)) from None

        ts = int(self._now())
        self._r.devices.update_heartbeat(device.id, ts, interval_s=interval, battery=battery,
                                         network=network, app_version=app_version,
                                         unrestricted_battery=unres, caps=caps)
        # Task 39 (security): ONLY `unreachable` -> `active`, as a compare-and-swap. ``device`` is the row read at
        # authentication time; a block / unpair / UNREGISTERED that committed since then must never be overwritten.
        if device.status == "unreachable":
            self._r.devices.transition(device.id, ("unreachable",), "active")
        withheld = self._replace_sims(device, sims, limits) if sims is not None else []
        self.publish_updated(device.id)
        out = {"server_time": ts, "interval_s": interval or self._interval(device)}
        if withheld:
            # Task 74b: another account holds these numbers. The heartbeat succeeds; the SIM row is kept without its number
            out["sims_withheld"] = sorted(sid for sid, _ in withheld)
            if self.conflicts is not None:
                from .db.sql_numbers import merge_holders
                self.conflicts.refused(device.account_id, merge_holders(h for _, h in withheld), "heartbeat")
        if self._r.contact_book.has_pending(device.id):          # Task 58: a missed contacts_apply push still resyncs
            out["contacts_changes_pending"] = True
        acct = self._r.accounts.get(device.account_id)
        if acct is not None:
            out["account"] = {"display": account_display(acct)}
        return out

    def update_fcm_token(self, device: Device, token: Any) -> tuple[bool, bool, Device]:
        """Stores a fresh FCM token pushed by the phone. Returns (token_changed, status_restored, fresh row).
        ``device`` is the row read at authentication time; the write is up to three conditional UPDATEs in ONE
        transaction (see ``DeviceRepo.repair_fcm_token``) so an unpair/block that lands meanwhile wins. An
        ``unregistered`` device is restored to ``active`` and only then is its offline flag re-armed; queued jobs
        already failed stay failed. A refused write raises the generic 401 (the device is no longer usable). The
        returned row is the one the write's own transaction saw (Task 39: never a status set by a later transaction)."""
        if not valid_fcm_token(token):
            log.warning("devices: fcm-token refused a malformed token device=%s (%s)", device.id, token_shape(token))
            raise DeviceError("bad_fcm_token", "fcm_token must be 20..4096 characters from A-Z a-z 0-9 _ : -",
                              status=422)
        res = self._r.devices.repair_fcm_token(device.id, token)
        if res is None:
            raise DeviceError("device_unusable", status=401)
        restored, fresh = res
        fresh = fresh or device
        if restored:
            self.publish_updated(device.id)
        return token != device.fcm_token, restored, fresh

    @staticmethod
    def _parse_sims(raw: Any) -> list[tuple[int, str, Optional[str]]]:
        if not isinstance(raw, list) or len(raw) > MAX_SIMS:
            raise DeviceError("bad_request", "invalid sims")
        out, seen = [], set()
        for item in raw:
            if not isinstance(item, dict):
                raise DeviceError("bad_request", "invalid sims")
            sid, num, label = item.get("subscription_id"), item.get("number") or "", item.get("label")
            if not _int(sid) or sid in seen:
                raise DeviceError("bad_request", "invalid sim subscription_id")
            if not isinstance(num, str) or len(num) > 64 or not (label is None or isinstance(label, str)):
                raise DeviceError("bad_request", "invalid sim")
            seen.add(sid)
            out.append((sid, num.strip(), label[:150] if label else None))
        return out

    def _replace_sims(self, device: Device, sims: list[tuple[int, str, Optional[str]]], limits=None) -> list:
        """Replaces the SIM list. The default SIM survives while it still exists; when it is unset (or its SIM went
        away) the SIM flagged default, else the FIRST reported SIM (the app lists SIMs in slot order), becomes the
        default. A vanished default is audited as ``device.default_sim_changed``. Empty list: default cleared."""
        aad = device.id.encode()
        new_ids = {s[0] for s in sims}
        flagged = next((o.subscription_id for o in self._r.devices.list_sims(device.id)
                        if o.is_default and o.subscription_id in new_ids), None)
        if device.default_sim is not None and device.default_sim in new_ids:
            new_default = device.default_sim
        else:
            new_default = flagged if flagged is not None else (sims[0][0] if sims else None)
        rows = [Sim(device_id=device.id, subscription_id=sid,
                    number_enc=self._crypto.encrypt(num.encode(), aad) if num else None,
                    label=label, is_default=(sid == new_default), mms_max_bytes=(limits or {}).get(sid),
                    login_bidx=sim_login_bidx(self._crypto, num, self._settings.default_region))
                for sid, num, label in sims]
        withheld = self._r.devices.replace_sims(device.id, rows, account_id=device.account_id) or []
        if new_default != device.default_sim:
            self._r.devices.set_default_sim(device.id, new_default)
            if device.default_sim is not None and self._audit is not None:
                self._audit.record(device.account_id, "device.default_sim_changed", "device", device.id,
                                   "reselected" if new_default is not None else "cleared")
        return withheld

    def _first_sim_default(self, device_id: str) -> None:
        """Sets the default SIM to the first SIM when it is unset and the device has SIMs."""
        d = self._r.devices.get(device_id)
        if d is None or d.default_sim is not None:
            return
        sims = self._r.devices.list_sims(device_id)
        if sims:
            flagged = next((x.subscription_id for x in sims if x.is_default), sims[0].subscription_id)
            self._r.devices.set_default_sim(device_id, flagged)

    # ---- probe / sweeps ----
    def push_configured(self) -> bool:
        return self._bell.configured()

    def probe(self, device: Device) -> FcmResult:
        res = self._bell.ring(device, "ping", f"ping-{uuid.uuid4().hex}")
        if res.status == "ok":
            self._r.devices.record_probe(device.id, int(self._now()))
        return res

    def _offline(self, device: Device) -> None:
        self._r.devices.set_offline_notified(device.id, True)
        self.publish_updated(device.id)
        try:
            self._events.on_event("device.offline",
                                  {"device_id": device.id, "account_id": device.account_id})
        except Exception as e:  # noqa: BLE001
            log.error("devices: event sink failed: %s", e.__class__.__name__)

    def sweep_probes(self, now: float) -> int:
        n = 0
        for d in self._r.devices.list_by_status("active"):
            p = d.probe_sent_ts
            if p is None or now - p <= PROBE_TIMEOUT_S:
                continue
            if d.last_heartbeat_ts is not None and d.last_heartbeat_ts > p:
                continue
            # conditional: a heartbeat landing since the listing wins
            if not self._r.devices.mark_unreachable(d.id, p):
                continue
            self.publish_updated(d.id)
            if not d.offline_notified:
                self._offline(d)
            n += 1
        return n

    def sweep_offline(self, now: float) -> int:
        n = 0
        for d in self._r.devices.list_by_status("active"):
            if d.offline_notified:
                continue
            ref = d.last_heartbeat_ts if d.last_heartbeat_ts is not None else d.created_ts
            if now - ref > 2 * self._interval(d):
                self._offline(d)
                n += 1
        return n

    # ---- views / management ----
    def view(self, device: Device, default_device_id: Optional[str]) -> dict:
        aad = device.id.encode()
        sims = []
        for s in self._r.devices.list_sims(device.id):
            try:
                num = self._crypto.decrypt(s.number_enc, aad).decode() if s.number_enc else None
            except Exception:  # noqa: BLE001
                num = None
            sims.append({"subscription_id": s.subscription_id, "number": num, "label": s.label,
                         "is_default": s.is_default, "mms_max_bytes": s.mms_max_bytes})
        return {"id": device.id, "name": device.name,
                "status": self.status(device, self._now()),
                "last_heartbeat_ts": device.last_heartbeat_ts, "battery": device.battery,
                "network": device.network, "app_version": device.app_version,
                "unrestricted_battery": device.unrestricted_battery,
                "default_sim": device.default_sim, "is_default": device.id == default_device_id,
                "sims": sims, "caps": sorted(device_caps(device)),
                # Task 74b: another account tried to register this phone's number (dismissed by the owner)
                "alerts": ([{"kind": "number_conflict", "ts": device.number_alert_ts}]
                           if device.number_alert_ts is not None else [])}

    def dismiss_alert(self, device: Device, kind: str) -> bool:
        if kind != "number_conflict":
            raise DeviceError("not_found", status=404)
        cleared = self._r.devices.clear_number_alert(device.id)
        if cleared:
            self.publish_updated(device.id)
        return cleared

    def update(self, device: Device, body: dict) -> None:
        if "name" in body:
            n = body["name"]
            if not isinstance(n, str) or not n.strip() or len(n.strip()) > 150:
                raise DeviceError("bad_request", "name must be 1..150 chars")
        if "default_sim" in body:
            ds = body["default_sim"]
            if ds is not None and not (_int(ds) and any(
                    s.subscription_id == ds for s in self._r.devices.list_sims(device.id))):
                raise DeviceError("bad_request", "default_sim must be an existing subscription id or null")
        if "default" in body and not isinstance(body["default"], bool):
            raise DeviceError("bad_request", "default must be boolean")
        if "name" in body:
            self._r.devices.rename(device.id, body["name"].strip())
        if "default_sim" in body:
            self._r.devices.set_default_sim(device.id, body["default_sim"])
        if "default" in body:
            self.set_default_device(device.account_id, device.id if body["default"] else None,
                                    only_if=None if body["default"] else device.id)
        if "name" in body or "default_sim" in body:
            self.publish_updated(device.id)

    def set_default_device(self, account_id: str, device_id: Optional[str],
                           only_if: Optional[str] = None) -> None:
        if device_id is not None:
            d = self._r.devices.get(device_id)
            if d is None or d.account_id != account_id:
                raise DeviceError("not_found", status=404)
        if only_if is not None:
            acct = self._r.accounts.get(account_id)
            if acct is None or acct.default_device_id != only_if:
                return
        self._r.accounts.set_default_device(account_id, device_id)
        self.publish_account(account_id)

    def block(self, device: Device) -> bool:
        """Admin action (reversible): DeviceAuth refuses it, no doorbell/probe is sent, queued jobs fail with
        ``device_blocked``. False when it is already blocked or revoked. An ``unregistered`` device can be blocked (it
        can reactivate itself). Task 39: a compare-and-swap from the non-blocked, non-revoked statuses, with the job
        failures in the same transaction, so a concurrent unpair/block/unblock is never overwritten (``device`` may be
        a stale read: the database decides)."""
        if device.status in ("blocked", "revoked"):
            return False
        failed = self._r.devices.transition(device.id, BLOCKABLE, "blocked", now=int(self._now()),
                                            fail_queued="device_blocked")
        if failed is None:
            return False
        self._r.jobs.announce(failed)
        self.publish_updated(device.id)
        return True

    def unblock(self, device: Device) -> bool:
        """Restores access: ``blocked`` -> ``active`` (compare-and-swap; False when it is no longer blocked). It is
        ``active`` at once, not ``unreachable``: the shown status is then ``online``/``stale`` from the last heartbeat
        and the next heartbeat re-establishes liveness. A device that was ``unregistered`` when it was blocked comes
        back ``active`` with its old token; the first doorbell answered UNREGISTERED flags it again (the phone repairs
        itself with PUT /device/fcm-token). Failed jobs stay failed."""
        if device.status != "blocked":
            return False
        if self._r.devices.transition(device.id, ("blocked",), "active") is None:
            return False
        self.publish_updated(device.id)
        return True

    def notify_unpair(self, device: Device) -> tuple[bool, Optional[str]]:
        """Best-effort `unpair` doorbell: one attempt, short timeout, no retries, never raises. Returns
        (phone_notified, reason) with reason one of fcm_unconfigured | push_failed | not_pushable."""
        if not self._bell.configured():
            return False, "fcm_unconfigured"
        box: dict = {}

        def run() -> None:
            try:
                box["res"] = self._bell.ring(device, "unpair", f"unpair-{uuid.uuid4().hex}")
            except BaseException as e:  # noqa: BLE001
                log.warning("devices: unpair doorbell failed: %s", e.__class__.__name__)
        t = threading.Thread(target=run, name="unpair-ring", daemon=True)
        t.start()
        t.join(REMOVE_PUSH_TIMEOUT_S)
        res = box.get("res")
        if res is None:                       # timed out or raised
            return False, "push_failed"
        if res.status == "ok":
            return True, None
        if res.status == "not_configured":
            return False, "fcm_unconfigured"
        if res.status in ("invalid", "unregistered"):
            return False, "not_pushable"
        return False, "push_failed"

    def remove(self, device: Device) -> tuple[bool, Optional[str]]:
        """Owner/admin removal: ring `unpair` FIRST (best effort, see notify_unpair), then revoke and delete the row
        (FK cascade removes SIMs, jobs, messages, contacts, webhooks and bound tokens). Push trouble never blocks it.
        Returns (phone_notified, reason)."""
        notified, reason = self.notify_unpair(device)
        self.unpair(device)                   # revokes, clears the default, fails queued jobs, drops contacts
        self._r.devices.delete(device.id)
        if self._live is not None:
            self._live.publish(device.account_id, "device.removed", {"device_id": device.id}, device.id)
        self.publish_account(device.account_id)      # the default may have moved to another device
        return notified, reason

    def _release_default(self, device: Device) -> None:
        """The device leaves the account: when it was the default, hand the default to the oldest remaining ACTIVE
        device (else the oldest remaining one, never a revoked one) in ONE conditional update, so the account never
        has zero defaults while devices remain. The successor gets its default SIM set if unset."""
        acct = self._r.accounts.get(device.account_id)
        if acct is None or acct.default_device_id != device.id:
            return
        rest = sorted((d for d in self._r.devices.list_for_account(device.account_id)
                       if d.id != device.id and d.status != "revoked"), key=lambda d: (d.created_ts or 0, d.id))
        succ = next((d for d in rest if d.status == "active"), rest[0] if rest else None)
        if self._r.accounts.swap_default_device(device.account_id, device.id, succ.id if succ else None) and succ:
            self._first_sim_default(succ.id)

    def unpair(self, device: Device) -> None:
        # from ANY status (revocation always wins), token cleared and queued jobs failed in the same transaction
        failed = self._r.devices.transition(device.id, None, "revoked", now=int(self._now()),
                                            fail_queued="device_revoked", values={"fcm_token": None})
        self._r.contacts.delete_for_device(device.id)       # synced contacts do not outlive the pairing
        self._r.contact_book.purge_device(device.id)        # nor do the web edits queued for it (Task 58)
        self._release_default(device)
        self._r.jobs.announce(failed or [])
