"""Identity providers (`local`, `firebase`) and account lifecycle."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from typing import Callable, Optional, Protocol

from .db.repos import Account, AccountRepo, Conflict, SettingsRepo

PBKDF2_ITERATIONS = 600_000
MAX_FAILURES = 5
LOCKOUT_S = 15 * 60
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 1024
FIREBASE_PREFIX = "firebase:"
BOOTSTRAP_KEY = "bootstrap_done"


class SetupRequired(Exception):
    """No admin exists yet; /setup must run before signup."""


class LastAdmin(Exception):
    """Refusing to reject/disable the last active admin."""


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return "pbkdf2_sha256$%d$%s$%s" % (iterations, base64.b64encode(salt).decode(),
                                       base64.b64encode(dk).decode())


def verify_password(password: str, stored: Optional[str]) -> bool:
    try:
        algo, iters, salt_b64, dk_b64 = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(dk_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected)


class IdentityProvider(Protocol):
    def authenticate(self, credentials: dict) -> Optional[Account]: ...


class LocalIdentity:
    def __init__(self, accounts: AccountRepo, now: Callable[[], float] = time.time,
                 iterations: int = PBKDF2_ITERATIONS):
        self._accounts = accounts
        self._now = now
        self._dummy = hash_password("dummy-password-for-timing", iterations)

    def authenticate(self, credentials: dict) -> Optional[Account]:
        username, password = credentials.get("username"), credentials.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            return None
        if len(password) > MAX_PASSWORD_LEN:
            return None
        acct = self._accounts.by_username(username.strip())
        if acct is None or not acct.password_hash:
            verify_password(password, self._dummy)  # equalise timing
            return None
        now = int(self._now())
        if acct.locked_until is not None:
            if acct.locked_until > now:
                verify_password(password, self._dummy)  # no timing shortcut when locked
                return None
            self._accounts.set_locked_until(acct.id, None)
            self._accounts.reset_failed_logins(acct.id)
        if not verify_password(password, acct.password_hash):
            if self._accounts.record_failed_login(acct.id) >= MAX_FAILURES:
                self._accounts.set_locked_until(acct.id, now + LOCKOUT_S)
            return None
        if (acct.failed_logins or acct.locked_until is not None) and not acct.totp_enabled:
            # with TOTP the counter is only reset after the second step succeeds (else a password holder
            # could guess codes forever by re-entering the password between attempts)
            self._accounts.reset_failed_logins(acct.id)
        return acct if acct.status == "active" else None


def _default_verifier(token: str, request, audience: str) -> dict:
    from google.oauth2 import id_token
    return id_token.verify_firebase_token(token, request, audience=audience)


def _default_request():
    from google.auth.transport import requests
    return requests.Request()


class FirebaseIdentity:
    def __init__(self, project_id: str, accounts: AccountRepo, *, signup_enabled: bool,
                 requires_approval: bool = True,
                 verifier: Callable = _default_verifier, request=None):
        self._project_id = project_id
        self._accounts = accounts
        self._signup_enabled = signup_enabled
        self._requires_approval = requires_approval
        self._verifier = verifier
        self._request = request

    def check(self, credentials: dict) -> tuple[Optional[Account], Optional[str]]:
        """(account, None) on success, else (None, reason). reason 'pending_approval' means
        the token is valid but the account awaits an admin."""
        token = credentials.get("id_token")
        if not isinstance(token, str) or not token:
            return None, "invalid"
        try:
            req = self._request if self._request is not None else (
                _default_request() if self._verifier is _default_verifier else None)
            claims = self._verifier(token, req, audience=self._project_id)
        except Exception:
            return None, "invalid"
        if not claims or claims.get("aud") != self._project_id:
            return None, "invalid"
        uid = claims.get("user_id") or claims.get("uid") or claims.get("sub")
        if not uid:
            return None, "invalid"
        acct = self._accounts.by_external_id(uid)
        if acct is None:
            if not self._signup_enabled:
                return None, "invalid"
            status = "pending" if self._requires_approval else "active"
            try:
                acct = self._accounts.create(f"{FIREBASE_PREFIX}{uid}", status=status,
                                             external_id=uid)
            except Conflict:
                acct = self._accounts.by_external_id(uid)
        if acct is None:
            return None, "invalid"
        if acct.status == "pending":
            return None, "pending_approval"
        return (acct, None) if acct.status == "active" else (None, "invalid")

    def authenticate(self, credentials: dict) -> Optional[Account]:
        return self.check(credentials)[0]


class AccountService:
    def __init__(self, accounts: AccountRepo, settings: SettingsRepo,
                 now: Callable[[], float] = time.time, *, requires_approval: bool = True,
                 iterations: int = PBKDF2_ITERATIONS):
        self._accounts = accounts
        self._settings = settings
        self._now = now
        self._requires_approval = requires_approval
        self._iterations = iterations

    @staticmethod
    def check_password(password: str) -> str:
        """The local password policy (signup, setup, CLI reset). Returns the password or raises ValueError."""
        if not isinstance(password, str) or not (MIN_PASSWORD_LEN <= len(password) <= MAX_PASSWORD_LEN):
            raise ValueError(f"password must be {MIN_PASSWORD_LEN}-{MAX_PASSWORD_LEN} characters")
        return password

    @staticmethod
    def _validate(username: str, password: str) -> str:
        if not isinstance(username, str) or not username.strip():
            raise ValueError("username required")
        username = username.strip()
        if username.lower().startswith(FIREBASE_PREFIX):
            raise ValueError(f"username may not start with {FIREBASE_PREFIX!r}")
        AccountService.check_password(password)
        return username

    def has_admin(self) -> bool:
        return any(a.role == "admin" for a in self._accounts.list_all())

    def signup(self, username: str, password: str) -> Account:
        """Raises SetupRequired (no admin yet), ValueError (invalid) or Conflict (duplicate)."""
        username = self._validate(username, password)
        if not self.has_admin():
            raise SetupRequired()
        return self._accounts.create(username, status="pending" if self._requires_approval else "active",
                                     password_hash=hash_password(password, self._iterations),
                                     now=int(self._now()))

    def create_first_admin(self, username: str, password: str) -> Optional[Account]:
        """Atomic: exactly one caller wins the `bootstrap_done` claim. None if setup is done."""
        if self.has_admin():
            return None
        username = self._validate(username, password)
        pw = hash_password(password, self._iterations)
        if not self._settings.set_if_absent(BOOTSTRAP_KEY, "1"):
            return None
        try:
            return self._accounts.create(username, role="admin", status="active",
                                         password_hash=pw, now=int(self._now()))
        except BaseException:
            self._settings.delete(BOOTSTRAP_KEY)  # release so setup can be retried
            raise

    def approve(self, account_id: str) -> bool:
        return self._set_status(account_id, "active")

    def reject(self, account_id: str) -> bool:
        acct = self._accounts.get(account_id)
        if acct is not None and acct.role == "admin" and acct.status == "active":
            others = [a for a in self._accounts.list_all()
                      if a.role == "admin" and a.status == "active" and a.id != acct.id]
            if not others:
                raise LastAdmin()
        return self._set_status(account_id, "rejected")

    def _set_status(self, account_id: str, status: str) -> bool:
        if self._accounts.get(account_id) is None:
            return False
        self._accounts.set_status(account_id, status)
        return True
