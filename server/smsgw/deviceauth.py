"""Authentication of device -> server calls: bearer device_auth + per-request signature."""
from __future__ import annotations

import hmac
from functools import wraps
from typing import Callable, Mapping, Optional

from flask import g, jsonify, request

from .db.repos import AccountRepo, DeviceRepo, Device
from .pairing import load_public_key, sha256_hex, verify_signature

SKEW_S = 300
BLOCKED_STATUSES = {"revoked", "unregistered", "disabled", "pending", "blocked"}
# Repair-path policy (PUT /device/fcm-token only): an `unregistered` device (FCM said its token is gone) must be able
# to push a fresh token, otherwise it could never recover. Every other status stays refused.
REPAIR_BLOCKED_STATUSES = BLOCKED_STATUSES - {"unregistered"}


class DeviceAuth:
    def __init__(self, devices: DeviceRepo, accounts: AccountRepo):
        self._devices = devices
        self._accounts = accounts

    def authenticate(self, headers: Mapping[str, str], method: str, path: str,
                     body: bytes, now: float,
                     allow_unregistered: bool = False) -> Optional[Device]:
        auth = headers.get("Authorization", "")
        if auth[:7].lower() != "bearer ":
            return None
        raw = auth[7:].strip()
        sig, ts = headers.get("X-Device-Signature", ""), headers.get("X-Device-Timestamp", "")
        if not raw or not sig or not ts:
            return None
        try:
            t = int(ts)
        except ValueError:
            return None
        if abs(now - t) > SKEW_S:
            return None
        h = sha256_hex(raw)
        dev = self._devices.by_auth_hash(h)
        if (dev is None or not dev.device_auth_hash or not dev.device_pubkey
                or not hmac.compare_digest(dev.device_auth_hash, h)
                or dev.status in (REPAIR_BLOCKED_STATUSES if allow_unregistered
                                  else BLOCKED_STATUSES)):
            return None
        owner = self._accounts.get(dev.account_id)      # read fresh on every request: no stale grants
        if owner is None or owner.status != "active":
            return None
        try:
            key = load_public_key(dev.device_pubkey)
        except Exception:
            return None
        msg = f"{method.upper()}|{path}|{sha256_hex(body)}|{ts}".encode()
        return dev if verify_signature(key, sig, msg) else None


def require_device(auth: DeviceAuth, now: Callable[[], float], allow_unregistered: bool = False):
    """Flask decorator: sets g.device or returns 401. ``allow_unregistered`` is only for the fcm-token repair route."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            path = request.full_path[:-1] if request.full_path.endswith("?") else request.full_path
            dev = auth.authenticate(request.headers, request.method, path,
                                    request.get_data(), now(), allow_unregistered)
            if dev is None:
                return jsonify(error="device authentication failed"), 401
            g.device = dev
            return fn(*a, **kw)
        return wrapper
    return deco
