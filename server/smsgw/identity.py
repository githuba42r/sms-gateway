"""Identity providers (`local`, `firebase`) and account lifecycle."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from typing import Callable, Optional, Protocol

from .db.repos import Account, AccountRepo, Conflict

PBKDF2_ITERATIONS = 600_000
MAX_FAILURES = 5
LOCKOUT_S = 15 * 60
MIN_PASSWORD_LEN = 8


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


_DUMMY_HASH = hash_password("dummy-password-for-timing")


class IdentityProvider(Protocol):
    def authenticate(self, credentials: dict) -> Optional[Account]: ...


class LocalIdentity:
    def __init__(self, accounts: AccountRepo, now: Callable[[], float] = time.time):
        self._accounts = accounts
        self._now = now

    def authenticate(self, credentials: dict) -> Optional[Account]:
        username, password = credentials.get("username"), credentials.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            return None
        acct = self._accounts.by_username(username)
        if acct is None or not acct.password_hash:
            verify_password(password, _DUMMY_HASH)  # equalise timing
            return None
        now = int(self._now())
        if acct.locked_until is not None:
            if acct.locked_until > now:
                return None
            self._accounts.set_locked_until(acct.id, None)
            self._accounts.reset_failed_logins(acct.id)
        if not verify_password(password, acct.password_hash):
            if self._accounts.record_failed_login(acct.id) >= MAX_FAILURES:
                self._accounts.set_locked_until(acct.id, now + LOCKOUT_S)
            return None
        if acct.failed_logins or acct.locked_until is not None:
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
                 verifier: Callable = _default_verifier, request=None):
        self._project_id = project_id
        self._accounts = accounts
        self._signup_enabled = signup_enabled
        self._verifier = verifier
        self._request = request

    def authenticate(self, credentials: dict) -> Optional[Account]:
        token = credentials.get("id_token")
        if not isinstance(token, str) or not token:
            return None
        try:
            req = self._request if self._request is not None else (
                _default_request() if self._verifier is _default_verifier else None)
            claims = self._verifier(token, req, audience=self._project_id)
        except Exception:
            return None
        if not claims or claims.get("aud") != self._project_id:
            return None
        uid = claims.get("user_id") or claims.get("uid") or claims.get("sub")
        if not uid:
            return None
        acct = self._accounts.by_external_id(uid)
        if acct is None:
            if not self._signup_enabled:
                return None
            try:
                acct = self._accounts.create(f"firebase:{uid}", status="active", external_id=uid)
            except Conflict:
                acct = self._accounts.by_external_id(uid)
        return acct if acct is not None and acct.status == "active" else None


class AccountService:
    def __init__(self, accounts: AccountRepo, now: Callable[[], float] = time.time):
        self._accounts = accounts
        self._now = now

    @staticmethod
    def _validate(username: str, password: str) -> None:
        if not isinstance(username, str) or not username.strip():
            raise ValueError("username required")
        if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
            raise ValueError(f"password must be at least {MIN_PASSWORD_LEN} characters")

    def signup(self, username: str, password: str) -> Account:
        """Create a `pending` user; raises ValueError (invalid) or Conflict (duplicate)."""
        self._validate(username, password)
        return self._accounts.create(username.strip(), status="pending",
                                     password_hash=hash_password(password),
                                     now=int(self._now()))

    def create_first_admin(self, username: str, password: str) -> Optional[Account]:
        """Only when no account exists; returns None otherwise."""
        if self._accounts.count() > 0:
            return None
        self._validate(username, password)
        return self._accounts.create(username.strip(), role="admin", status="active",
                                     password_hash=hash_password(password),
                                     now=int(self._now()))

    def approve(self, account_id: str) -> bool:
        return self._set_status(account_id, "active")

    def reject(self, account_id: str) -> bool:
        return self._set_status(account_id, "rejected")

    def _set_status(self, account_id: str, status: str) -> bool:
        if self._accounts.get(account_id) is None:
            return False
        self._accounts.set_status(account_id, status)
        return True
