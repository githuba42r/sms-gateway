"""Identity providers (`local`, `firebase`) and account lifecycle."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable, Optional, Protocol

from .db.repos import Account, AccountRepo, Conflict, GoogleLink, SettingsRepo
from .db.sql_common import new_id
from .mail import mask_email, normalise_email

PBKDF2_ITERATIONS = 600_000
MAX_FAILURES = 5
LOCKOUT_S = 15 * 60
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 1024
FIREBASE_PREFIX = "firebase:"
MAX_USERNAME_LEN = 150
MAX_DISPLAY_NAME_LEN = 100
# bidirectional embeddings / overrides / isolates: they reorder what follows them, so a name could imitate another one
_BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
BOOTSTRAP_KEY = "bootstrap_done"


class SetupRequired(Exception):
    """No admin exists yet; /setup must run before signup."""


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


@dataclass(frozen=True)
class FirebaseResult:
    account: Optional[Account]
    reason: Optional[str]
    google_email: Optional[str] = None     # the caller's OWN Google address, masked (only for signup_disabled)
    via: Optional[str] = None              # "google_claim" when an invitation claim linked the account
    claim_spent: bool = False              # the claim cookie (if any) reached a terminal outcome: clear it
    linked: Optional[str] = None           # a Google link was recorded by this sign-in: its via (invitation | signup)


def _emailed(tok) -> bool:
    try:
        d = json.loads(tok.meta or "{}")
    except ValueError:
        return False
    return isinstance(d, dict) and d.get("emailed") is True


class FirebaseIdentity:
    def __init__(self, project_id, accounts: AccountRepo, *, signup_enabled=False,
                 requires_approval=True,
                 verifier: Callable = _default_verifier, request=None,
                 account_tokens=None, on_event: Optional[Callable] = None,
                 now: Callable[[], float] = time.time, links=None):
        self._project_id_src = project_id      # str or callable returning the CURRENT project id (audience)
        self._accounts = accounts
        self._tokens, self._on_event, self._now = account_tokens, on_event, now
        self._signup_enabled = signup_enabled
        self._requires_approval = requires_approval
        self._verifier = verifier
        self._request = request
        self._links = links                    # googlelinks.GoogleLinks: the link rows written at sign-in

    def check(self, credentials: dict, claim=None) -> tuple[Optional[Account], Optional[str]]:
        """(account, None) on success, else (None, reason). reason 'pending_approval' means
        the token is valid but the account awaits an admin."""
        r = self.check_ex(credentials, claim)
        return r.account, r.reason

    def verify(self, credentials: dict) -> Optional[tuple[str, dict]]:
        """(uid, claims) of a Google ID token verified against the CURRENT project id (audience), else None. Shared by
        sign-in and by linking a Google account from the security page."""
        token = credentials.get("id_token") if isinstance(credentials, dict) else None
        if not isinstance(token, str) or not token:
            return None
        project_id = _val(self._project_id_src)
        if not project_id:
            return None
        try:
            req = self._request if self._request is not None else (
                _default_request() if self._verifier is _default_verifier else None)
            claims = self._verifier(token, req, audience=project_id)
        except Exception:
            return None
        if not claims or claims.get("aud") != project_id:
            return None
        uid = claims.get("user_id") or claims.get("uid") or claims.get("sub")
        if not uid or not isinstance(uid, str):
            return None
        return uid, claims

    @staticmethod
    def verified_email(claims: dict) -> Optional[str]:
        """The token's Google email iff Google verified it (only a verified address is recorded on a link)."""
        em = claims.get("email")
        return em if claims.get("email_verified") is True and isinstance(em, str) and em else None

    def _new_link(self, uid: str, claims: dict, via: str) -> GoogleLink:
        if self._links is not None:
            return self._links.new(uid, self.verified_email(claims), via)
        now = int(self._now())        # no crypto wired (unit tests): the link without its email
        return GoogleLink(id=new_id(), account_id="", uid=uid, via=via, linked_ts=now, last_used_ts=now)

    def check_ex(self, credentials: dict, claim=None) -> FirebaseResult:
        """Like ``check`` plus the details the login endpoint reports. ``claim`` is a verified invitation claim
        (``inviteclaim.Claim``): evaluation order is (a) uid already linked -> normal login, (b) valid claim ->
        link THAT invited account, (c) email-equal invited account, (d) signup rules. (b), (c) and (d) record the
        Google link in the transaction that activates or creates the account."""
        spent = claim is not None
        got = self.verify(credentials)
        if got is None:
            return FirebaseResult(None, "invalid")
        uid, claims = got
        masked = mask_email(claims.get("email")) if isinstance(claims.get("email"), str) else None
        acct = self._accounts.by_google_uid(uid)
        via = linked = None
        if acct is not None and claim is not None:
            # a Google account belongs to ONE account: it cannot accept an invitation for another one. The invitation is
            # not consumed (its link still works with another Google account or a password); the claim cookie is cleared
            return FirebaseResult(None, "google_already_linked", claim_spent=True)
        if acct is not None and self._links is not None:
            self._links.touch(uid)                       # each Google sign-in: last_used_ts
        if acct is None and claim is not None:
            return self._claim_link(claims, uid, claim, masked)
        if acct is None:
            acct = self._link_invited(claims, uid)
            linked = "invitation" if acct is not None else None
        if acct is None:
            if not _val(self._signup_enabled):
                return FirebaseResult(None, "signup_disabled", masked)
            if not any(a.role == "admin" for a in self._accounts.list_all()):
                return FirebaseResult(None, "setup_required")   # Google must never create the first account: /setup comes first
            status = "pending" if _val(self._requires_approval) else "active"
            try:
                acct = self._accounts.create(f"{FIREBASE_PREFIX}{uid}", status=status,
                                             google_link=self._new_link(uid, claims, "signup"))
                linked = "signup"
            except Conflict:
                acct = self._accounts.by_google_uid(uid)
        if acct is None:
            return FirebaseResult(None, "invalid")
        if acct.status == "pending":
            return FirebaseResult(None, "pending_approval", claim_spent=spent, linked=linked)
        if acct.status == "active":
            return FirebaseResult(acct, None, via=via, claim_spent=spent, linked=linked)
        return FirebaseResult(None, "invalid", claim_spent=spent)

    def _claim_link(self, claims: dict, uid: str, claim, masked: Optional[str]) -> FirebaseResult:
        """The invitation claim authorises linking THIS Google user to the claimed invited account, whatever the
        Google email is. Needs a verified Google email, a still-live token (consumed atomically, so concurrent
        claims have exactly one winner) and an account that is still ``invited``."""
        if claims.get("email_verified") is not True:
            return FirebaseResult(None, "google_email_unverified", claim_spent=True)
        dead = FirebaseResult(None, "invitation_expired", claim_spent=True)
        if self._tokens is None:
            return dead
        tok = self._tokens.consume_by_id(claim.token_id, "invite", int(self._now()))
        if tok is None or tok.account_id != claim.account_id:
            if tok is not None:
                self._tokens.unconsume_if_latest(tok.id, tok.account_id, "invite", int(self._now()))   # not the claim's: untouched
            return dead
        cand = self._accounts.get(claim.account_id)
        if cand is None or cand.status != "invited":
            return dead
        try:
            won = self._accounts.activate_invited(cand.id, password_hash=None, email_verified=_emailed(tok),
                                                  google_link=self._new_link(uid, claims, "invitation"))
        except Conflict:
            # a failed activation must not burn the invitation, but a Resend that landed meanwhile keeps the old one dead
            self._tokens.unconsume_if_latest(tok.id, tok.account_id, "invite", int(self._now()))
            return FirebaseResult(None, "invalid", claim_spent=True)
        if not won:
            return dead
        fresh = self._accounts.get(cand.id)
        if fresh is None:
            return FirebaseResult(None, "invalid", claim_spent=True)
        if self._on_event is not None:
            self._on_event("invitation_accepted", fresh, via="google_claim", google_email=masked)
        return FirebaseResult(fresh, None, masked, via="google_claim", claim_spent=True, linked="invitation")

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
            won = self._accounts.activate_invited(cand.id, password_hash=None, email_verified=True,
                                                  google_link=self._new_link(uid, claims, "invitation"))
        except Conflict:
            self._tokens.unconsume_if_latest(tok.id, tok.account_id, "invite", int(self._now()))   # see _claim_link
            return None
        if not won:
            return self._accounts.by_google_uid(uid)        # lost a race to another sign-in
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

    def hash_password(self, password: str) -> str:
        """A PBKDF2 hash of ``password`` at this server's iteration count (Task 71: self-service password change)."""
        return hash_password(password, self._iterations)

    @staticmethod
    def check_password(password: str) -> str:
        """The local password policy (signup, setup, CLI reset). Returns the password or raises ValueError."""
        if not isinstance(password, str) or not (MIN_PASSWORD_LEN <= len(password) <= MAX_PASSWORD_LEN):
            raise ValueError(f"password must be {MIN_PASSWORD_LEN}-{MAX_PASSWORD_LEN} characters")
        return password

    @staticmethod
    def check_username(username: object) -> str:
        """The username rule of signup, invitations and renames. Returns the trimmed name or raises ValueError."""
        if not isinstance(username, str) or not username.strip():
            raise ValueError("username required")
        username = username.strip()
        if len(username) > MAX_USERNAME_LEN:
            raise ValueError(f"username must be at most {MAX_USERNAME_LEN} characters")
        if username.lower().startswith(FIREBASE_PREFIX):
            raise ValueError(f"username may not start with {FIREBASE_PREFIX!r}")
        return username

    @staticmethod
    def check_display_name(value: object) -> Optional[str]:
        """The optional display name: None or "" (after trimming) clears it; otherwise 1-100 characters of plain text, no
        control, line-separator or bidirectional-override characters. Returns the trimmed name (or None) or raises ValueError."""
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("display name must be text")
        v = value.strip()
        if not v:
            return None
        if len(v) > MAX_DISPLAY_NAME_LEN:
            raise ValueError(f"display name must be at most {MAX_DISPLAY_NAME_LEN} characters")
        if any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") or ord(ch) in _BIDI for ch in v):
            raise ValueError("display name may not contain control characters")
        return v

    @staticmethod
    def _validate(username: str, password: str) -> str:
        username = AccountService.check_username(username)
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
