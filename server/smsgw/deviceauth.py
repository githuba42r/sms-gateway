"""Authentication of device -> server calls: bearer device_auth + per-request signature."""
from __future__ import annotations

import hashlib
import hmac
import threading
from collections import OrderedDict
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
# Task 71 (L1): a verified request signature is remembered until its timestamp leaves the skew window, and an exact
# repeat of (device, signature) inside that window is refused with the generic 401 (the phone retries later with a
# fresh timestamp and signature; a generic 401 never wipes it, docs/api.md). The Android key is ECDSA, whose
# signatures are randomised, so two genuine requests never share one. Per process, like the rate limiters.
SEEN_MAX = 200_000


class SeenSignatures:
    """Bounded, thread-safe memory of verified signatures: key -> expiry (unix seconds)."""

    def __init__(self, max_entries: int = SEEN_MAX):
        self._max = max_entries
        self._seen: "OrderedDict[bytes, float]" = OrderedDict()
        self._lock = threading.Lock()

    def first_use(self, device_id: str, signature: str, expires: float, now: float) -> bool:
        """True (and remembered) the first time; False for a repeat that has not expired yet."""
        k = hashlib.sha256(f"{device_id}|{signature}".encode()).digest()
        with self._lock:
            while self._seen:                                   # drop expired entries from the oldest end
                old_k, old_exp = next(iter(self._seen.items()))
                if old_exp >= now and len(self._seen) < self._max:
                    break
                self._seen.popitem(last=False)
            exp = self._seen.get(k)
            if exp is not None and exp >= now:
                return False
            self._seen[k] = expires
            return True


class DeviceAuth:
    def __init__(self, devices: DeviceRepo, accounts: AccountRepo):
        self._devices = devices
        self._accounts = accounts
        self._seen = SeenSignatures()

    def authenticate(self, headers: Mapping[str, str], method: str, path: str,
                     body: bytes, now: float,
                     allow_unregistered: bool = False) -> Optional[Device]:
        return self.check(headers, method, path, body, now, allow_unregistered)[0]

    def check(self, headers: Mapping[str, str], method: str, path: str, body: bytes, now: float,
              allow_unregistered: bool = False) -> "tuple[Optional[Device], Optional[str]]":
        """(device, None) on success, else (None, code) with code ``device_unknown`` | ``device_revoked`` | ``None`` (generic).

        ``device_unknown`` is only returned for a well-formed request (Bearer + signature + timestamp headers, timestamp
        within the skew) whose bearer hash matches no row: the 256-bit bearer cannot be guessed, so this reveals nothing
        about which ids exist. ``device_revoked`` is only returned after the request signature verified against the stored
        key, so only the real phone learns it. Every other failure (missing pieces, skew, bad signature, blocked,
        unregistered, disabled, pending, inactive owner) is the generic reply."""
        auth = headers.get("Authorization", "")
        if auth[:7].lower() != "bearer ":
            return None, None
        raw = auth[7:].strip()
        sig, ts = headers.get("X-Device-Signature", ""), headers.get("X-Device-Timestamp", "")
        if not raw or not sig or not ts:
            return None, None
        try:
            t = int(ts)
        except ValueError:
            return None, None
        if abs(now - t) > SKEW_S:
            return None, None
        h = sha256_hex(raw)
        dev = self._devices.by_auth_hash(h)
        if dev is None or not dev.device_auth_hash or not hmac.compare_digest(dev.device_auth_hash, h):
            return None, "device_unknown"
        if not dev.device_pubkey:
            return None, None
        owner = self._accounts.get(dev.account_id)      # read fresh on every request: no stale grants
        if owner is None or owner.status != "active":
            return None, None
        refused = dev.status in (REPAIR_BLOCKED_STATUSES if allow_unregistered else BLOCKED_STATUSES)
        if refused and dev.status != "revoked":
            return None, None
        try:
            key = load_public_key(dev.device_pubkey)
        except Exception:
            return None, None
        msg = f"{method.upper()}|{path}|{sha256_hex(body)}|{ts}".encode()
        if not verify_signature(key, sig, msg):
            return None, None
        if not self._seen.first_use(dev.id, sig, t + SKEW_S, now):
            return None, None                                   # replay of a request already accepted (L1)
        return (None, "device_revoked") if refused else (dev, None)


def failure_limiter(services, limit: int = 300, window_s: int = 60):
    """Hook for ``require_device``: counts every refused device call per client IP and answers 429 when over the cap
    (a removed phone retries a handful of times; an attacker probing bearers is stopped)."""
    from .ratelimit import client_key, rate_limit

    def hook() -> None:
        rate_limit(services, f"devauth:fail:ip:{client_key()}", limit, window_s)
    return hook


def require_device(auth: DeviceAuth, now: Callable[[], float], allow_unregistered: bool = False,
                   on_failure: Optional[Callable[[], None]] = None):
    """Flask decorator: sets g.device or returns 401 (``device_unknown`` / ``device_revoked`` / the generic message, see
    ``DeviceAuth.check``). ``allow_unregistered`` is only for the fcm-token repair route."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            path = request.full_path[:-1] if request.full_path.endswith("?") else request.full_path
            dev, code = auth.check(request.headers, request.method, path,
                                   request.get_data(), now(), allow_unregistered)
            if dev is None:
                if on_failure is not None:
                    on_failure()
                return jsonify(error=code or "device authentication failed"), 401
            g.device = dev
            return fn(*a, **kw)
        return wrapper
    return deco
