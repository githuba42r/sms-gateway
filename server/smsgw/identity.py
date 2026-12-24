"""Identity providers (`local`, `firebase`) and account lifecycle."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from typing import Callable, Optional, Protocol

from .db.repos import Account, AccountRepo, Conflict, SettingsRepo
from .mail import normalise_email

PBKDF2_ITERATIONS = 600_000
MAX_FAILURES = 5
LOCKOUT_S = 15 * 60
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 1024
FIREBASE_PREFIX = "firebase:"
BOOTSTRAP_KEY = "bootstrap_done"


class SetupRequired(Exception):
    """No admin exists yet; /setup must run before signup."""


class InvalidState(Exception):
    """The account's status does not allow this action (e.g. approving an invitation)."""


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
        # Reserve an attempt atomically before verifying: concurrent guesses cannot exceed MAX_FAILURES.
        if not self._accounts.reserve_login_attempt(acct.id, int(self._now()), MAX_FAILURES, LOCKOUT_S):
            verify_password(password, self._dummy)  # no timing shortcut when locked
            return None
        if not verify_password(password, acct.password_hash):
            return None                              # the reserved attempt stands as a failure
        if acct.totp_enabled:
            # the reservation is refunded but the counter is NOT cleared: only a completed second step
            # clears it (else a password holder could guess codes forever by re-entering the password)
            self._accounts.release_login_attempt(acct.id, MAX_FAILURES)
        else:
            self._accounts.clear_login_failures(acct.id)
        return acct if acct.status == "active" else None


def _default_verifier(token: str, request, audience: str) -> dict:
    from google.oauth2 import id_token
    return id_token.verify_firebase_token(token, request, audience=audience)


def _default_request():
    from google.auth.transport import requests
    return requests.Request()


def _val(v):
    """A setting given either as a plain value or as a callable read at use time (run-time editable settings)."""
    return v() if callable(v) else v


class FirebaseIdentity:
    def __init__(self, project_id, accounts: AccountRepo, *, signup_enabled=False,
                 requires_approval=True,
                 verifier: Callable = _default_verifier, request=None,
                 account_tokens=None, on_event: Optional[Callable] = None,
                 now: Callable[[], float] = time.time):
        self._project_id_src = project_id      # str or callable returning the CURRENT project id (audience)
        self._accounts = accounts
        self._tokens, self._on_event, self._now = account_tokens, on_event, now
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
        project_id = _val(self._project_id_src)
        if not project_id:
            return None, "invalid"
        try:
            req = self._request if self._request is not None else (
                _default_request() if self._verifier is _default_verifier else None)
            claims = self._verifier(token, req, audience=project_id)
        except Exception:
            return None, "invalid"
        if not claims or claims.get("aud") != project_id:
            return None, "invalid"
        uid = claims.get("user_id") or claims.get("uid") or claims.get("sub")
        if not uid:
            return None, "invalid"
        acct = self._accounts.by_external_id(uid)
        if acct is None:
            acct = self._link_invited(claims, uid)
        if acct is None:
            if not _val(self._signup_enabled):
                return None, "signup_disabled"
            if not any(a.role == "admin" for a in self._accounts.list_all()):
                return None, "setup_required"   # Google must never create the first account: /setup comes first
            status = "pending" if _val(self._requires_approval) else "active"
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

    def _link_invited(self, claims: dict, uid: str) -> Optional[Account]:
        """An invited account whose email equals the token's VERIFIED Google email is activated and linked to
        this Google uid. Never links on an unverified email, and never links an account that is not invited."""
        if claims.get("email_verified") is not True:
            return None
        try:
            norm = normalise_email(claims.get("email"))
        except ValueError:
            return None
        cand = self._accounts.by_email(norm)
        if cand is None or cand.status != "invited":
            return None
        # the invitation must still be live (7-day lifetime, not revoked/replaced): consume it atomically first.
        # An expired or revoked invitation is simply "not linkable" (the caller answers a generic 403).
        tok = None if self._tokens is None else self._tokens.consume_live_for_account(cand.id, "invite", int(self._now()))
        if tok is None:
            return None
        try:
            won = self._accounts.activate_invited(cand.id, password_hash=None, external_id=uid, email_verified=True)
        except Conflict:
            self._tokens.unconsume(tok.id)                  # a failed activation must not burn the invitation
            return None
        if not won:
            return self._accounts.by_external_id(uid)       # lost a race to another sign-in
        fresh = self._accounts.get(cand.id)
        if self._on_event is not None and fresh is not None:
            self._on_event("invitation_accepted", fresh)
        return fresh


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

    def signup(self, username: str, password: str, email: Optional[str] = None, *,
               verify_email: bool = False) -> Account:
        """Raises SetupRequired (no admin yet), ValueError (invalid), Conflict (duplicate username) or
        EmailTaken. ``verify_email``: the account waits in status ``unverified`` for its emailed link
        (the web API requires an email; direct callers such as tests may omit it)."""
        username = self._validate(username, password)
        if email is not None:
            normalise_email(email)
        em = email.strip() if email is not None else None
        if not self.has_admin():
            raise SetupRequired()
        status = "unverified" if verify_email else ("pending" if _val(self._requires_approval) else "active")
        return self._accounts.create(username, status=status,
                                     password_hash=hash_password(password, self._iterations),
                                     now=int(self._now()), email=em)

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
        """Make an account ``active``: approves a ``pending`` (or, as an admin override, ``unverified``) signup and
        re-enables a ``disabled`` or ``rejected`` one. Never an ``invited`` account (it has no password yet and
        is activated by its invitation link): ``InvalidState``. False when the account does not exist."""
        acct = self._accounts.get(account_id)
        if acct is not None and acct.status == "invited":
            raise InvalidState()
        return self._set_status(account_id, "active")

    def reject(self, account_id: str) -> bool:
        acct = self._accounts.get(account_id)
        if acct is not None and acct.status == "invited":
            raise InvalidState()
        if acct is not None and acct.role == "admin" and acct.status == "active":
            others = [a for a in self._accounts.list_all()
                      if a.role == "admin" and a.status == "active" and a.id != acct.id]
            if not others:
                raise LastAdmin()
        # never-active accounts are "rejected"; an account that was active is "disabled" (its data is real:
        # only "unverified"/never-used "rejected" accounts may ever be displaced or purged)
        was_active = acct is not None and (acct.status in ("active", "disabled") or acct.activated_ts is not None)
        return self._set_status(account_id, "disabled" if was_active else "rejected")

    def _set_status(self, account_id: str, status: str) -> bool:
        if self._accounts.get(account_id) is None:
            return False
        self._accounts.set_status(account_id, status)
        return True
