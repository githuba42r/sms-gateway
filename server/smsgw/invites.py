"""One-time emailed links and the account lifecycle built on them: signup verification, admin invitations,
email change, TOTP email recovery tokens.

Tokens are 32 random bytes (urlsafe); only their SHA-256 is stored. Consumption is one atomic UPDATE
(``used_ts IS NULL AND expires_ts > now``), so a link works once even under concurrent requests, and issuing a
new token for the same (account, kind) kills the older one. Links are always built from ``Settings.public_url``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from typing import Callable, Optional

from .db.repos import Account, AccountToken, Conflict, EmailTaken, Repos
from .identity import FIREBASE_PREFIX, AccountService, _val, hash_password
from .mail import MailService, normalise_email
from .twofactor import TwoFactorService

log = logging.getLogger(__name__)

INVITE_TTL_S = 7 * 86400
VERIFY_TTL_S = 24 * 3600
RECOVER_TTL_S = 30 * 60
EMAIL_CHANGE_TTL_S = 24 * 3600
SQUAT_AFTER_S = VERIFY_TTL_S          # an unverified/rejected holder this old (its link has expired) can be displaced
PURGE_UNVERIFIED_AFTER_S = 48 * 3600
ROLES = ("admin", "user")

PATHS = {"invite": "invite", "verify_email": "verify-email", "email_change": "verify-email",
         "totp_recover": "totp/recover"}


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class AccountTokens:
    def __init__(self, repo, now: Callable[[], float] = time.time):
        self._repo, self._now = repo, now

    def issue(self, account_id: str, kind: str, ttl_s: int, meta: Optional[dict] = None) -> str:
        raw = secrets.token_urlsafe(32)
        now = int(self._now())
        self._repo.issue(account_id, kind, hash_token(raw), expires_ts=now + ttl_s, now=now,
                         meta=json.dumps(meta, separators=(",", ":")) if meta else None)
        return raw

    def consume(self, raw: object, kinds: tuple[str, ...]) -> Optional[AccountToken]:
        if not isinstance(raw, str) or not 20 <= len(raw) <= 200:
            return None
        return self._repo.consume(hash_token(raw), kinds, int(self._now()))

    def revoke(self, account_id: str, kind: str) -> None:
        self._repo.revoke(account_id, kind, int(self._now()))


def meta_of(tok: AccountToken) -> dict:
    try:
        d = json.loads(tok.meta or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


class AccountLifecycle:
    def __init__(self, repos: Repos, accounts: AccountService, mail: MailService, public_url: str,
                 now: Callable[[], float] = time.time, *, on_event: Optional[Callable] = None,
                 iterations: int = 600_000, requires_approval: bool = True):
        self._repos, self._accounts, self._mail = repos, accounts, mail
        self._base, self._now = public_url.rstrip("/"), now
        self._on_event = on_event or (lambda *a, **k: None)
        self._iterations, self._requires_approval = iterations, requires_approval
        self.tokens = AccountTokens(repos.account_tokens, now)

    # ---- links ----
    def link(self, kind: str, raw: str) -> str:
        return f"{self._base}/{PATHS[kind]}/{raw}"

    # ---- signup + verification ----
    def signup(self, username: str, password: str, email: str) -> str:
        """Returns the resulting status. A duplicate email returns the status a new account would have, and
        creates nothing (the caller answers identically). Raises ValueError, SetupRequired, Conflict (username)."""
        normalise_email(email)                                  # validates; the address is stored as typed
        em = email.strip()
        verify = self._mail.configured()
        self._reclaim(em)
        try:
            acct = self._accounts.signup(username, password, email=em, verify_email=verify)
        except EmailTaken:
            return "unverified" if verify else ("pending" if _val(self._requires_approval) else "active")
        if verify:
            self._send_verify(acct, em)
        return acct.status

    def _reclaim(self, email: str) -> None:
        """Frees an address held only by a stale ``unverified``/``rejected`` account (older than the 24 h
        verification window), so nobody can park a victim's address. An active, invited or young holder stays."""
        self._repos.accounts.reclaim_email(normalise_email(email), ("unverified", "rejected"),
                                           int(self._now()) - SQUAT_AFTER_S)

    def purge_unverified(self, now: float) -> tuple[int, int]:
        """Scheduler housekeeping (hourly): delete never-used ``unverified`` accounts older than 48 h and clear the
        email of never-used ``rejected`` ones. Accounts that were ever active (``disabled`` etc.) are never touched.
        Returns (deleted, cleared)."""
        return self._repos.accounts.purge_stale(int(now) - PURGE_UNVERIFIED_AFTER_S)

    def _send_verify(self, acct: Account, email: str) -> None:
        raw = self.tokens.issue(acct.id, "verify_email", VERIFY_TTL_S)
        self._mail.send(email, "[SMS Gateway] Confirm your email address",
                        "Confirm your email address to finish creating your SMS Gateway account "
                        f"{acct.username}:\n\n{self.link('verify_email', raw)}\n\n"
                        "The link works once and expires in 24 hours. If you did not sign up, ignore this email.\n")

    def verify_email(self, raw: object) -> Optional[dict]:
        """Consumes a signup-verification or email-change token. {"status"|"email"} on success, else None."""
        tok = self.tokens.consume(raw, ("verify_email", "email_change"))
        if tok is None:
            return None
        acct = self._repos.accounts.get(tok.account_id)
        if acct is None:
            return None
        if tok.kind == "verify_email":
            if acct.status != "unverified":
                return None
            nxt = "pending" if _val(self._requires_approval) else "active"
            if not self._repos.accounts.set_status_if(acct.id, "unverified", nxt):
                return None
            self._repos.accounts.set_email(acct.id, acct.email or "", verified=True)
            return {"status": nxt}
        meta = meta_of(tok)
        new, bound = meta.get("email"), meta.get("h")
        if not new or acct.status != "active":
            return None
        if bound is not None and bound != TwoFactorService.password_tag(acct):
            return None                                    # the password changed since the request
        try:
            self._repos.accounts.set_email(acct.id, new, verified=True)
        except Conflict:
            return None
        if new.strip().lower() != (acct.email or "").strip().lower():     # re-verifying one's own address changes nothing
            self._on_event("email_changed", acct, new_email=new)
        return {"email": new}

    # ---- invitations ----
    def invite(self, username: str, email: str, role: str) -> tuple[Account, Optional[str]]:
        """Returns (account, link). ``link`` only when no email could be sent. ValueError / Conflict / EmailTaken."""
        normalise_email(email)
        em = email.strip()
        if role not in ROLES:
            raise ValueError("role must be admin or user")
        username = (username or "").strip() if isinstance(username, str) else ""
        if not username or len(username) > 150 or username.lower().startswith(FIREBASE_PREFIX):
            raise ValueError("invalid username")
        self._reclaim(em)
        acct = self._repos.accounts.create(username, role=role, status="invited", email=em,
                                           now=int(self._now()))
        return acct, self._send_invite(acct)

    def _send_invite(self, acct: Account) -> Optional[str]:
        # meta records whether the link goes by email: only then does using it prove control of the mailbox
        raw = self.tokens.issue(acct.id, "invite", INVITE_TTL_S, meta={"emailed": self._mail.configured()})
        link = self.link("invite", raw)
        if self._mail.send(acct.email, "[SMS Gateway] You have been invited",
                           f"An administrator invited you to SMS Gateway as {acct.username}. Open this link to set "
                           f"your password:\n\n{link}\n\nThe link works once and expires in 7 days. If you were not "
                           "expecting this, ignore this email.\n"):
            return None
        return link                                         # no email possible: the admin copies it, shown once

    def resend(self, account_id: str) -> Optional[tuple[Account, Optional[str]]]:
        acct = self._repos.accounts.get(account_id)
        if acct is None or acct.status != "invited":
            return None
        return acct, self._send_invite(acct)

    def revoke(self, account_id: str) -> Optional[bool]:
        """True removed, False exists but is not invited, None unknown."""
        acct = self._repos.accounts.get(account_id)
        if acct is None:
            return None
        if acct.status != "invited":
            return False
        self._repos.account_tokens.delete_for_account(account_id)
        return self._repos.accounts.delete_if_status(account_id, "invited")

    def accept_invite(self, raw: object, password: object) -> Optional[Account]:
        """ValueError for a policy violation (the token is NOT consumed); None for a bad/used/expired token."""
        pw = AccountService.check_password(password)  # type: ignore[arg-type]
        tok = self.tokens.consume(raw, ("invite",))
        if tok is None:
            return None
        acct = self._repos.accounts.get(tok.account_id)
        if acct is None or acct.status != "invited":
            return None
        if not self._repos.accounts.activate_invited(acct.id, password_hash=hash_password(pw, self._iterations),
                                                     email_verified=meta_of(tok).get("emailed") is True):
            return None
        fresh = self._repos.accounts.get(acct.id)
        self._on_event("invitation_accepted", fresh)
        return fresh


    def claim_target(self, raw: object) -> Optional[tuple[Account, AccountToken]]:
        """Read-only: the invited account and live invitation token behind an invitation link, else None.
        Nothing is consumed; the token is only consumed when the Google login that follows completes."""
        if not isinstance(raw, str) or not 20 <= len(raw) <= 200:
            return None
        tok = self._repos.account_tokens.live_by_hash(hash_token(raw), ("invite",), int(self._now()))
        acct = self._repos.accounts.get(tok.account_id) if tok else None
        if tok is None or acct is None or acct.status != "invited":
            return None
        return acct, tok

    def claim_account(self, claim) -> Optional[Account]:
        """The invited account a claim cookie still points at (same live token, account still invited), else None."""
        if claim is None:
            return None
        tok = self._repos.account_tokens.live_by_id(claim.token_id, "invite", int(self._now()))
        acct = self._repos.accounts.get(claim.account_id)
        if tok is None or tok.account_id != claim.account_id or acct is None or acct.status != "invited":
            return None
        return acct

    # ---- email change ----
    def request_email_change(self, acct: Account, new_email: str) -> bool:
        """Mails a verification link to the NEW address. True if a link was sent. An address that belongs to
        someone else (or is the account's own) sends nothing and returns False: callers answer identically."""
        normalise_email(new_email)                              # ValueError if invalid
        new = new_email.strip()
        other = self._repos.accounts.by_email(new)
        if other is not None and (other.id != acct.id or acct.email_verified):
            return False                          # someone else's, or already ours and verified: nothing to do
        raw = self.tokens.issue(acct.id, "email_change", EMAIL_CHANGE_TTL_S,
                                meta={"email": new, "h": TwoFactorService.password_tag(acct)})
        return self._mail.send(new, "[SMS Gateway] Confirm your new email address",
                               f"Confirm this address for your SMS Gateway account {acct.username}:\n\n"
                               f"{self.link('email_change', raw)}\n\nThe link works once and expires in 24 hours. "
                               "If you did not ask for this, ignore this email: nothing changes until it is used.\n")

    # ---- TOTP email recovery ----
    def send_recovery_link(self, acct: Account, password_tag: str) -> bool:
        raw = self.tokens.issue(acct.id, "totp_recover", RECOVER_TTL_S, meta={"h": password_tag})
        return self._mail.send(acct.email, "[SMS Gateway] Account recovery link",
                               f"Someone who knows the password for {acct.username} asked to recover the account "
                               f"without an authenticator code. If that was you, open this link:\n\n"
                               f"{self.link('totp_recover', raw)}\n\nIt works once and expires in 30 minutes. "
                               "Using it turns off two-factor authentication and all recovery codes, then you set "
                               "up a new authenticator. If it was not you, ignore this email (and consider changing "
                               "your password).\n")


def user_view(a: Account) -> dict:
    return {"id": a.id, "username": a.username, "email": a.email, "email_verified": a.email_verified,
            "role": a.role, "status": a.status, "created_ts": a.created_ts,
            "kind": "google" if (a.google_linked and not a.password_hash) else "local",
            "totp_enabled": a.totp_enabled, "google_linked": a.google_linked, "google_links": a.google_link_count}


