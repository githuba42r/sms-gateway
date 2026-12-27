"""Administrator edits of another account (/api/v1/admin/users/<id>/profile|password|totp|google): display name, username,
email, a new password, two-factor off, Google accounts unlinked.

Any account, other administrators included (owner ruling 2026-12-26), but never the administrator's own one here
(``400 cannot_modify_self``: that is the "Your account" dialog). Owner ruling 2026-12-27: an administrator's change is applied AT ONCE
and needs no confirmation by email ("admin change without email, user change with email confirmation"); only a user's own
changes wait for an emailed link (ownchanges.py). A new email address is never written directly: it gets the same verification link as
the account's own email change and the current address stays until the link is opened. A new password is never mailed (the administrator
tells the person), and the rule that no account loses its last way in (``last_sign_in_method``) applies to administrators as well.
The audit log records field NAMES only; the values (names, addresses, passwords) never go into the audit log or the application
log. Nothing here reads messages, contacts, API keys, webhook targets or SIM numbers."""
from __future__ import annotations

import dataclasses
from typing import Any

from .adminops import AdminError
from .db.repos import Account, Conflict
from .googlelinks import MAX_LINKS
from .identity import AccountService
from .invites import ADMIN_EMAIL_CHANGE_TTL_S
from .mail import mask_email, normalise_email
from .notify import SecurityNotifier

_SAY = {"display_name": "display name", "username": "username"}


class UserEdits:
    def __init__(self, services):
        self._s, self._r = services, services.repos
        self._notify = SecurityNotifier(services.mail, services.settings)

    def target(self, actor: Account, account_id: str) -> Account:
        a = self._r.accounts.get(account_id)
        if a is None:
            raise AdminError("not_found", 404)
        if a.id == actor.id:
            raise AdminError("cannot_modify_self", 400, "edit your own account in the Your account dialog")
        return a

    def _audit(self, actor: Account, a: Account, action: str, detail=None) -> None:
        self._s.audit.record(actor.id, action, "user", a.id, detail)

    # ---- profile ----
    def update_profile(self, actor: Account, account_id: str, body: dict[str, Any]) -> dict:
        """Any subset of display_name / username / email. The display name and username change at once. A different email
        starts the account's own email-change verification (AccountLifecycle.request_email_change: a link to the NEW address,
        valid 24 hours, one pending change per account; the current address and its verified state stay until the link is
        opened, and the old address is told then). Nothing is written when no email can be sent (409 smtp_not_configured) or
        the address belongs to another account (409 email_taken). Clearing the email is not offered.
        Returns {"changed": [field names], "email_pending": bool, "pending_email": masked address or None}."""
        a = self.target(actor, account_id)
        kw: dict[str, Any] = {}
        norm = None
        try:
            if "display_name" in body:
                kw["display_name"] = AccountService.check_display_name(body["display_name"])
            if "username" in body:
                kw["username"] = AccountService.check_username(body["username"])
            if "email" in body:
                norm = normalise_email(body["email"])          # also refuses None / "": an address cannot be removed here
                kw["email"] = body["email"].strip()
        except ValueError as e:
            raise AdminError("invalid", 422, str(e)) from None
        if not kw:
            raise AdminError("nothing_to_change", 400, "send display_name, username and/or email")
        changed = [k for k in ("display_name", "username") if k in kw and kw[k] != getattr(a, k)]
        email = norm is not None and norm != (a.email_norm or "")
        if email:                                             # checked before anything is written
            if not self._s.mail.configured():
                raise AdminError("smtp_not_configured", 409, "outgoing email is not set up, so a new address cannot be verified")
            if a.status != "active":
                raise AdminError("invalid_state", 409, "only an active account can change its email address")
            if self._r.accounts.by_email(norm) is not None:
                raise AdminError("email_taken", 409, "another account uses this email address")
        if changed:
            try:
                if not self._r.accounts.update_profile(a.id, **{k: kw[k] for k in changed}):
                    raise AdminError("not_found", 404)
            except Conflict:
                raise AdminError("username_taken", 409, "another account has this username") from None
        if email:
            self._s.lifecycle.request_email_change(self._r.accounts.get(a.id), kw["email"], ttl_s=ADMIN_EMAIL_CHANGE_TTL_S)
        fields = changed + (["email"] if email else [])
        if fields:
            self._audit(actor, a, "admin.user.profile_update", "fields=" + ",".join(fields) + (";email=pending" if email else ""))
        if changed:
            self._notify("changed_by_admin", dataclasses.replace(a, username=kw.get("username", a.username)),
                         fields=", ".join(_SAY[k] for k in changed))
        return {"changed": fields, "email_pending": email, "pending_email": mask_email(kw["email"]) if email else None}

    # ---- password ----
    def set_password(self, actor: Account, account_id: str, body: dict[str, Any]) -> None:
        """A new local password, applied at once and NOT mailed (the administrator tells the person). Every browser of the
        account is signed out and its lockout is cleared. A Google-only account (no password, a Google link) may be given one
        as a local fallback, except while Google sign-in is required."""
        a = self.target(actor, account_id)
        new = body.get("new_password")
        if not isinstance(body.get("confirm_password"), str) or body.get("confirm_password") != new:
            raise AdminError("password_mismatch", 422, "the two new passwords differ")
        try:
            AccountService.check_password(new)
        except ValueError as e:
            raise AdminError("invalid_password", 422, str(e)) from None
        if a.status == "invited":
            raise AdminError("invalid_state", 409, "an invited account sets its password through the invitation link")
        if not a.password_hash and a.google_linked and a.role != "admin" and self._s.auth.google_required():
            raise AdminError("no_local_password", 409,
                             "Google sign-in is required on this server, so this Google-only account cannot get a password")
        self._r.accounts.set_password_hash(a.id, self._s.accounts.hash_password(new))
        self._r.accounts.clear_login_failures(a.id)
        self._r.accounts.bump_session_epoch(a.id)                 # every browser of that account signs in again
        self._audit(actor, a, "admin.user.password_set")

    # ---- two-factor ----
    def reset_totp(self, actor: Account, account_id: str) -> None:
        a = self.target(actor, account_id)
        if not a.totp_enabled:
            raise AdminError("not_enabled", 409, "two-factor authentication is not on for this account")
        self._s.twofactor.reset(a.id, event="totp_reset_by_admin")    # also ends every session of the account
        self._audit(actor, a, "admin.user.totp_reset")

    # ---- Google accounts ----
    def google_links(self, actor: Account, account_id: str) -> dict:
        a = self.target(actor, account_id)
        return {"links": self._s.links.list(a.id), "limit": MAX_LINKS, "required": self._s.auth.google_required()}

    def google_unlink(self, actor: Account, account_id: str, link_id: str) -> None:
        """The same rule as the account's own de-link (GoogleLinkRepo.remove): never its last way in."""
        a = self.target(actor, account_id)
        res = self._s.links.unlink(a, link_id, google_required=self._s.auth.google_required())
        if res == "not_found":
            raise AdminError("not_found", 404)
        if res == "needs_credentials":
            raise AdminError("needs_credentials", 409, "the account needs a password and an email address first")
        if res == "last_method":
            raise AdminError("last_sign_in_method", 409, "it would leave the account without a way to sign in")
        self._audit(actor, a, "admin.user.google_unlink")
        self._notify("google_unlinked_by_admin", self._r.accounts.get(a.id))
