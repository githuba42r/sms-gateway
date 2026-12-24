"""TOTP two-factor for local accounts: enrolment, second-step verification, half-login challenge.

TASK 21 EXTENSION POINTS (email recovery, not implemented here), search for "TASK 21":
  * ``resolve_challenge`` is the only place that turns the half-login token into an account; the email
    recovery request endpoint must call it (so "password step already passed" is enforced the same way).
  * ``TwoFactorService.reset(account_id)`` is the single "remove all TOTP state" operation (secret, last
    step, recovery hashes). Email recovery, the CLI and the admin page should all call it.
  * ``issue_challenge(acct, purpose=...)``: the signed payload carries a ``purpose``; recovery links should
    live in ``account_tokens`` (hashed, single-use), not in this signer.
  * ``on_event`` hook: called with ("totp_enabled" | "totp_disabled" | "totp_recovery_used", account) so
    Task 21 can send the security-notification emails without touching the callers.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Callable, Optional

from . import totp
from .crypto.envelope import EnvelopeCrypto
from .db.repos import Account, AccountRepo
from .identity import LOCKOUT_S, MAX_FAILURES

CHALLENGE_TTL_S = 300
PURPOSE_LOGIN = "totp-login"
ISSUER = "SMS Gateway"


@dataclass(frozen=True)
class FactorResult:
    ok: bool
    via: Optional[str] = None            # "totp" | "recovery"
    remaining: Optional[int] = None      # recovery codes left after a recovery use


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class TwoFactorService:
    def __init__(self, accounts: AccountRepo, crypto: EnvelopeCrypto, master_key: bytes,
                 now: Callable[[], float] = time.time, *, recovery_iterations: int = totp.RECOVERY_ITERATIONS,
                 on_event: Optional[Callable[[str, Account], None]] = None):
        self._accounts, self._crypto, self._now = accounts, crypto, now
        self._iters = recovery_iterations
        self._sign_key = hmac.new(master_key, b"smsgw|totp-challenge", hashlib.sha256).digest()
        self._on_event = on_event or (lambda kind, acct: None)      # TASK 21: notification hook

    # ---- applicability ----
    @staticmethod
    def is_local(acct: Account) -> bool:
        return acct.external_id is None and not acct.username.lower().startswith("firebase:")

    # ---- encryption ----
    @staticmethod
    def _aad(acct: Account) -> bytes:
        return acct.id.encode() + b":totp"

    def _secret(self, acct: Account) -> Optional[str]:
        if not acct.totp_secret_enc:
            return None
        try:
            return self._crypto.decrypt(acct.totp_secret_enc, self._aad(acct)).decode()
        except Exception:  # noqa: BLE001
            return None

    # ---- state ----
    def status(self, acct: Account) -> dict:
        n = len(self._hashes(acct)) if acct.totp_enabled else 0
        return {"applicable": True, "totp_enabled": bool(acct.totp_enabled), "recovery_codes_remaining": n,
                "pending": bool(acct.totp_secret_enc) and not acct.totp_enabled}

    @staticmethod
    def _hashes(acct: Account) -> list[str]:
        try:
            v = json.loads(acct.recovery_hashes or "[]")
        except ValueError:
            return []
        return [h for h in v if isinstance(h, str)] if isinstance(v, list) else []

    def _new_codes(self) -> tuple[list[str], str]:
        codes = totp.new_recovery_codes()
        return codes, json.dumps([totp.hash_recovery_code(c, self._iters) for c in codes])

    # ---- enrolment ----
    def begin(self, acct: Account) -> tuple[str, str]:
        secret = totp.generate_secret()
        self._accounts.begin_totp(acct.id, self._crypto.encrypt(secret.encode(), self._aad(acct)))
        return secret, totp.provisioning_uri(acct.username, secret, ISSUER)

    def confirm(self, acct: Account, code: str) -> Optional[list[str]]:
        """Activates on a valid code; returns the recovery codes (shown once) or None."""
        secret = self._secret(acct)
        if acct.totp_enabled or secret is None:
            return None
        step = totp.verify(secret, code, self._now())
        if step is None:
            return None
        codes, blob = self._new_codes()
        self._accounts.enable_totp(acct.id, last_step=step, recovery_hashes=blob)
        self._on_event("totp_enabled", acct)
        return codes

    def regenerate_recovery_codes(self, acct: Account) -> list[str]:
        codes, blob = self._new_codes()
        cur = self._accounts.get(acct.id)
        self._accounts.replace_recovery_hashes(acct.id, cur.recovery_hashes if cur else None, blob)
        return codes

    def reset(self, account_id: str) -> None:
        """Remove every trace of TOTP from the account (TASK 21: the one operation recovery calls)."""
        acct = self._accounts.get(account_id)
        self._accounts.disable_totp(account_id)
        if acct is not None and acct.totp_enabled:
            self._on_event("totp_disabled", acct)

    # ---- second factor check (shared by login, disable and regenerate) ----
    def is_locked(self, acct: Account) -> bool:
        now = int(self._now())
        if acct.locked_until is None:
            return False
        if acct.locked_until > now:
            return True
        self._accounts.set_locked_until(acct.id, None)      # lock expired: fresh start, like the password step
        self._accounts.reset_failed_logins(acct.id)
        return False

    def record_failure(self, acct: Account) -> None:
        """Same counter and lockout as password failures."""
        if self._accounts.record_failed_login(acct.id) >= MAX_FAILURES:
            self._accounts.set_locked_until(acct.id, int(self._now()) + LOCKOUT_S)

    def check(self, acct_id: str, *, code: object = None, recovery_code: object = None) -> FactorResult:
        """Verify a TOTP code or a recovery code. Counts a failure (shared lockout); never resets the counter:
        the caller does that once the whole login succeeded."""
        acct = self._accounts.get(acct_id)
        if acct is None or not acct.totp_enabled or self.is_locked(acct):
            return FactorResult(False)
        res = FactorResult(False)
        if isinstance(code, str) and code.strip():
            secret = self._secret(acct)
            step = totp.verify(secret, code, self._now(), last_step=acct.totp_last_step) if secret else None
            if step is not None and self._accounts.advance_totp_step(acct.id, step):
                res = FactorResult(True, "totp")
        elif isinstance(recovery_code, str) and recovery_code.strip():
            hashes = self._hashes(acct)
            idx = totp.match_recovery_code(recovery_code, hashes)
            if idx is not None:
                left = hashes[:idx] + hashes[idx + 1:]
                if self._accounts.replace_recovery_hashes(acct.id, acct.recovery_hashes, json.dumps(left)):
                    res = FactorResult(True, "recovery", len(left))
                    self._on_event("totp_recovery_used", acct)
        if not res.ok:
            self.record_failure(acct)
        return res

    # ---- half-login challenge ----
    def issue_challenge(self, acct: Account, purpose: str = PURPOSE_LOGIN) -> str:
        payload = json.dumps({"p": purpose, "a": acct.id, "e": int(self._now()) + CHALLENGE_TTL_S},
                             separators=(",", ":")).encode()
        sig = hmac.new(self._sign_key, payload, hashlib.sha256).digest()
        return _b64(payload) + "." + _b64(sig)

    def resolve_challenge(self, token: object, purpose: str = PURPOSE_LOGIN) -> tuple[Optional[Account], str]:
        """(account, "") or (None, "invalid_challenge" | "challenge_expired"). TASK 21: email recovery calls this."""
        try:
            raw_p, raw_s = str(token).split(".")
            payload, sig = _unb64(raw_p), _unb64(raw_s)
            if not hmac.compare_digest(sig, hmac.new(self._sign_key, payload, hashlib.sha256).digest()):
                return None, "invalid_challenge"
            d = json.loads(payload)
            if d.get("p") != purpose:
                return None, "invalid_challenge"
            if int(d["e"]) < int(self._now()):
                return None, "challenge_expired"
            acct = self._accounts.get(d["a"])
        except Exception:  # noqa: BLE001
            return None, "invalid_challenge"
        if acct is None or acct.status != "active" or not acct.totp_enabled:
            return None, "invalid_challenge"
        return acct, ""
