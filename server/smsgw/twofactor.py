"""TOTP two-factor for local accounts: enrolment, second-step verification, half-login challenge.

Email recovery (Task 21) hooks into this module at three points:
  * ``resolve_challenge`` is the only place that turns the half-login token into an account; the email recovery
    request endpoint calls it, so "the password step already passed" is enforced the same way as at login.
  * ``reset(account_id, event=...)`` is the single "remove all TOTP state" operation (secret, last step,
    recovery hashes). The user's own disable, email recovery ("totp_recovered"), the CLI and the admin action
    all call it. Recovery links live in ``account_tokens`` (hashed, single-use), bound to ``password_tag``.
  * ``on_event`` is wired in ``Services.build`` to ``notify.SecurityNotifier``: ("totp_enabled" |
    "totp_disabled" | "totp_recovered" | "totp_recovery_used", account); ``totp_recovery_used`` is not mailed.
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

RECOVERY_CAS_TRIES = 3


class EnrolmentConflict(Exception):
    """Another request changed the TOTP state first (concurrent confirm / begin / regenerate)."""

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
        """Local 2FA applies to accounts that sign in with a password. A Google-linked invited account keeps its
        password if it set one (it can still sign in locally, so TOTP protects that path); linked and
        password-less (Google-only) or Firebase-created accounts are not local: Google handles their 2FA."""
        if acct.username.lower().startswith("firebase:"):
            return False
        return not acct.google_linked or acct.password_hash is not None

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

    def verify_pending(self, acct: Account, code: str) -> Optional[int]:
        """The TOTP step of ``code`` against the pending enrolment secret, None for a bad code. Activates nothing.
        Raises EnrolmentConflict when there is no pending secret or two-factor is already on."""
        secret = self._secret(acct)
        if acct.totp_enabled or secret is None:
            raise EnrolmentConflict()
        return totp.verify(secret, code, self._now())

    @staticmethod
    def enrolment_tag(acct: Account) -> str:
        """Short hash of the pending enrolment secret: an emailed activation link dies when the setup is restarted."""
        return hashlib.sha256(acct.totp_secret_enc or b"").hexdigest()[:16]

    def activate(self, acct: Account, step: int) -> list[str]:
        """Switches two-factor on for the pending secret (``step`` = the verified code's step); returns the recovery
        codes (shown once). Raises EnrolmentConflict if the pending secret changed or was activated meanwhile
        (compare-and-set on the exact secret that was verified, secret and recovery hashes stored in one UPDATE)."""
        codes, blob = self._new_codes()
        if not self._accounts.enable_totp(acct.id, expected_secret_enc=acct.totp_secret_enc,
                                          last_step=step, recovery_hashes=blob):
            raise EnrolmentConflict()
        self._accounts.bump_session_epoch(acct.id)     # Task 71 (L3): every other browser signs in again, with the code
        self._on_event("totp_enabled", acct)
        return codes

    def confirm(self, acct: Account, code: str) -> Optional[list[str]]:
        """Activates on a valid code; returns the recovery codes (shown once), None for a bad code.
        Raises EnrolmentConflict (see ``verify_pending`` / ``activate``)."""
        step = self.verify_pending(acct, code)
        return None if step is None else self.activate(acct, step)

    def regenerate_recovery_codes(self, acct: Account) -> list[str]:
        """Never returns codes that were not stored: bounded CAS retry, else EnrolmentConflict."""
        codes, blob = self._new_codes()
        for _ in range(RECOVERY_CAS_TRIES):
            cur = self._accounts.get(acct.id)
            if cur is None or not cur.totp_enabled:
                break
            if self._accounts.replace_recovery_hashes(acct.id, cur.recovery_hashes, blob):
                return codes
        raise EnrolmentConflict()

    def reset(self, account_id: str, *, event: str = "totp_disabled") -> None:
        """Remove every trace of TOTP from the account: the one operation the user's own disable, the email
        recovery and the admin action all call. ``event`` names the notification ("totp_recovered" for recovery)."""
        acct = self._accounts.get(account_id)
        self._accounts.disable_totp(account_id)
        if acct is not None and acct.totp_enabled:
            self._accounts.bump_session_epoch(account_id)   # Task 71 (L3): a 2FA change ends every cookie session
            self._on_event(event, acct)

    # ---- second factor check (shared by login, disable and regenerate) ----
    def reserve(self, acct: Account) -> bool:
        """Atomically take one attempt from the shared lockout window (False: locked)."""
        return self._accounts.reserve_login_attempt(acct.id, int(self._now()), MAX_FAILURES, LOCKOUT_S)

    def check(self, acct_id: str, *, code: object = None, recovery_code: object = None,
              reserved: bool = False) -> FactorResult:
        """Verify a TOTP code or a recovery code. An attempt is reserved first (``reserved=True`` when the
        caller already did), so a wrong answer is already counted in the shared lockout; success leaves the
        counter alone: the caller clears it once the whole login succeeded."""
        acct = self._accounts.get(acct_id)
        if acct is None or not acct.totp_enabled:
            return FactorResult(False)
        if not reserved and not self.reserve(acct):
            return FactorResult(False)
        if isinstance(code, str) and code.strip():
            secret = self._secret(acct)
            step = totp.verify(secret, code, self._now(), last_step=acct.totp_last_step) if secret else None
            if step is not None and self._accounts.advance_totp_step(acct.id, step):
                return FactorResult(True, "totp")
        elif isinstance(recovery_code, str) and recovery_code.strip():
            hashes = self._hashes(acct)
            idx = totp.match_recovery_code(recovery_code, hashes)
            if idx is not None:
                left = hashes[:idx] + hashes[idx + 1:]
                if self._accounts.replace_recovery_hashes(acct.id, acct.recovery_hashes, json.dumps(left)):
                    self._on_event("totp_recovery_used", acct)
                    return FactorResult(True, "recovery", len(left))
        return FactorResult(False)

    def clear_failures(self, account_id: str) -> None:
        self._accounts.clear_login_failures(account_id)

    # ---- half-login challenge ----
    def issue_challenge(self, acct: Account, purpose: str = PURPOSE_LOGIN) -> str:
        payload = json.dumps({"p": purpose, "a": acct.id, "e": int(self._now()) + CHALLENGE_TTL_S,
                              "h": self._pw_tag(acct)},
                             separators=(",", ":")).encode()
        sig = hmac.new(self._sign_key, payload, hashlib.sha256).digest()
        return _b64(payload) + "." + _b64(sig)

    @staticmethod
    def _pw_tag(acct: Account) -> str:
        """Short hash of the current password hash: a password reset (CLI/admin) kills outstanding challenges."""
        return hashlib.sha256((acct.password_hash or "").encode()).hexdigest()[:16]

    password_tag = _pw_tag          # public name: recovery links bind to the password they were requested under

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
        if not hmac.compare_digest(str(d.get("h")), self._pw_tag(acct)):
            return None, "invalid_challenge"
        return acct, ""
