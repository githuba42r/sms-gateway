"""A signed-in user's OWN changes to the account, confirmed by an emailed link before anything is stored.

Owner ruling 2026-12-27: a change of the display name, username, password, two-factor (on and off), removing the local password
or unlinking a Google account needs no current password and no authenticator code, but waits for the person to approve it by
email; an unapproved change is dropped after 8 hours (an expired token cannot be used; nothing is purged). Linking a Google
account needs no email (the Google sign-in itself proves it). A new email address keeps its own verification link to the NEW
address (invites.py ``request_email_change``, also 8 hours).

A change is an ``account_tokens`` row (hashed, single use; ``meta`` = {action, args, h, e, m}) plus an email with a link
``/approve/<token>`` to the account's VERIFIED address. Opening the link changes nothing: the page shows the change in words and
the token holder approves or declines it (POST /api/v1/account/approve). ``args`` holds the proposed change (the new password HASH,
never the plaintext). The link dies when the state the change was based on moved: ``h`` binds the password, ``e`` the session
epoch (password changes only), ``m`` the email address; ``check`` is run again when the change is applied. Every action has its own
token kind (<= 16 characters), so several changes can wait at once; a new one of the same action replaces the older one.

The condition for all of this is ``by_email``: a verified address AND working outgoing mail. Without it the routes keep the
password (+ code) authorisation and apply at once. The audit log records field NAMES only."""
from __future__ import annotations

from typing import Any, Optional

from .adminops import AdminError
from .db.repos import Account, AccountToken, Conflict
from .identity import AccountService
from .invites import OWN_CHANGE_TTL_S, hash_token, meta_of
from .mail import mask_email
from .notify import SecurityNotifier
from .twofactor import EnrolmentConflict, TwoFactorService

KINDS = {"profile": "own_prof", "password": "own_pw", "totp_on": "own_tfon", "totp_off": "own_tfof",
         "pw_remove": "own_pwrm", "google_unlink": "own_gunl"}
BY_KIND = {v: k for k, v in KINDS.items()}
BIND_EPOCH = ("password", "pw_remove")         # these die when any session was signed out (the epoch moved)
PROPOSALS_PER_HOUR = 10                        # per account
FIELD_WORDS = {"display_name": "display name", "username": "username"}


def summary_of(action: str, args: dict) -> str:
    """The change in words (no values), for the email and the approval page."""
    if action == "profile":
        names = [FIELD_WORDS[f] for f in ("display_name", "username") if f in args]
        return "change your " + " and ".join(names or ["details"])
    return {"password": "set a new password",
            "totp_on": "turn on two-factor authentication",
            "totp_off": "turn off two-factor authentication",
            "pw_remove": "remove your local password and two-factor authentication (you then sign in with Google only)",
            "google_unlink": "unlink a Google account"}[action]


class OwnChanges:
    def __init__(self, services):
        self._s, self._r = services, services.repos
        self._notify = SecurityNotifier(services.mail, services.settings)

    def _now(self) -> int:
        return int(self._s.now())

    def by_email(self, a: Account) -> bool:
        """The change can be confirmed by email: an active account with a verified address and working outgoing mail."""
        return a.status == "active" and self._s.lifecycle.can_confirm_by_email(a)

    # ---- what is possible ----
    def check(self, a: Account, action: str, args: dict) -> None:
        """The change is still possible for the account as it is now (at the request and again when it is approved)."""
        if action == "profile":
            if "username" in args:
                other = self._r.accounts.by_username(args["username"])
                if other is not None and other.id != a.id:
                    raise AdminError("username_taken", 409, "another account has this username")
        elif action == "password":
            if not a.password_hash:
                raise AdminError("not_applicable", 409, "this account has no local password")
        elif action == "totp_on":
            if a.totp_enabled:
                raise AdminError("already_enabled", 409, "two-factor authentication is already on for this account")
            if not TwoFactorService.is_local(a):
                raise AdminError("not_applicable", 409, "this account has no local password: Google handles its two-step verification")
        elif action == "totp_off":
            if not a.totp_enabled:
                raise AdminError("not_enabled", 409, "two-factor authentication is not on for this account")
        elif action == "pw_remove":
            if a.role == "admin":
                raise AdminError("admin_keeps_password", 403, "administrators keep their local sign-in")
            if not a.google_linked:
                raise AdminError("no_google_link", 409, "link a Google account first: it would be the only way to sign in")
        elif action == "google_unlink":
            self._check_unlink(a, args.get("link_id"))

    def _check_unlink(self, a: Account, link_id: Any) -> None:
        """The rules of GoogleLinks.unlink / GoogleLinkRepo.remove, without removing anything."""
        links = self._r.google_links.list_for_account(a.id)
        if not any(x.id == link_id for x in links):
            raise AdminError("not_found", 404)
        if len(links) == 1 and a.password_hash and not a.email:
            raise AdminError("needs_credentials", 409,
                             "set a password and an email address before unlinking the last Google account")
        if len(links) <= 1 and (not a.password_hash or (self._s.auth.google_required() and a.role != "admin")):
            raise AdminError("last_sign_in_method", 409,
                             "this is the last way to sign in to the account: link another Google account first")

    # ---- asking (the signed-in person's side) ----
    def propose(self, a: Account, action: str, args: dict, *, fields: Optional[list[str]] = None) -> dict:
        """Checks, issues the token and mails the link. Returns {"pending": True, "email": masked address, "expires_in"}.
        The caller has established ``by_email``. AdminError: the action's own refusals, 429 rate_limited, 502 email_not_sent."""
        self.check(a, action, args)
        if not self._s.limiter.allow(f"ownchg:acct:{a.id}", PROPOSALS_PER_HOUR, 3600):
            raise AdminError("rate_limited", 429, "too many requests: try again later")
        kind = KINDS[action]
        meta = {"action": action, "args": args, "h": TwoFactorService.password_tag(a), "m": self._s.lifecycle.email_tag(a)}
        if action in BIND_EPOCH:
            meta["e"] = a.session_epoch
        raw = self._s.lifecycle.tokens.issue(a.id, kind, OWN_CHANGE_TTL_S, meta=meta)
        if not self._notify.request("own_change_request", a, link=self._s.lifecycle.link(kind, raw), summary=summary_of(action, args)):
            self._s.lifecycle.tokens.revoke(a.id, kind)
            raise AdminError("email_not_sent", 502, "the confirmation email could not be queued, so nothing was changed")
        self._s.audit.record(a.id, f"account.{action}.requested", "user", a.id, "fields=" + ",".join(fields) if fields else None)
        return {"pending": True, "email": mask_email(a.email), "expires_in": OWN_CHANGE_TTL_S}

    # ---- the link (token holder's side) ----
    def target(self, raw: object) -> Optional[tuple[Account, AccountToken, str, dict]]:
        """Read-only: (account, live token, action, args) behind an approval link, else None. Nothing is consumed."""
        if not isinstance(raw, str) or not 20 <= len(raw) <= 200:
            return None
        tok = self._r.account_tokens.live_by_hash(hash_token(raw), tuple(BY_KIND), self._now())
        a = self._r.accounts.get(tok.account_id) if tok else None
        if tok is None or a is None or a.status != "active" or not a.email or not a.email_verified:
            return None
        meta, action = meta_of(tok), BY_KIND[tok.kind]
        if (meta.get("m") != self._s.lifecycle.email_tag(a) or meta.get("h") != TwoFactorService.password_tag(a)
                or not isinstance(meta.get("args"), dict) or (action in BIND_EPOCH and meta.get("e") != a.session_epoch)):
            return None
        return a, tok, action, meta["args"]

    def describe(self, a: Account, tok: AccountToken, action: str, args: dict) -> dict:
        """What the approval page shows. ``problem`` is set when the change is no longer possible (decline only)."""
        d: dict[str, Any] = {"action": action, "summary": summary_of(action, args), "expires_ts": tok.expires_ts,
                             "username": a.username}
        if action == "profile":
            was = args.get("was") if isinstance(args.get("was"), dict) else {}
            d["fields"] = [{"field": FIELD_WORDS[f], "from": was.get(f), "to": args[f]}
                           for f in ("display_name", "username") if f in args]
        elif action == "google_unlink":
            label = next((x.get("email") for x in self._s.links.list(a.id) if x.get("id") == args.get("link_id")), None)
            d["google"] = label or "a Google account"
        elif action == "password":
            d["fields"] = [{"field": "password", "from": "your current password", "to": "a new password"}]
        try:
            self.check(a, action, args)
            if action == "totp_on" and (not a.totp_secret_enc or args.get("s") != TwoFactorService.enrolment_tag(a)):
                raise AdminError("enrolment_changed", 409, "the two-factor setup was restarted since this link was sent: set it up again")
        except AdminError as e:
            d["problem"] = {"error": e.code, "detail": e.detail}
        return d

    def _audit(self, a: Account, action: str, outcome: str, fields: Optional[list[str]] = None) -> None:
        detail = "via=email_link" + (";fields=" + ",".join(fields) if fields else "")
        self._s.audit.record(a.id, f"account.{action}.{outcome}", "user", a.id, detail)

    def decide(self, a: Account, tok: AccountToken, action: str, args: dict, decision: str) -> dict:
        """Approve (apply) or decline (drop). Returns {"recovery_codes": [...]} for turning two-factor on, else {};
        {"signed_out": True} when every browser of the account was signed out. AdminError for what cannot be done."""
        if decision == "decline":
            if self._r.account_tokens.consume_by_id(tok.id, tok.kind, self._now()) is None:
                raise AdminError("invalid_or_expired", 400)
            self._audit(a, action, "declined")
            return {}
        self.check(a, action, args)
        if action == "totp_on" and (not a.totp_secret_enc or args.get("s") != TwoFactorService.enrolment_tag(a)):
            raise AdminError("enrolment_changed", 409, "the two-factor setup was restarted since this link was sent: set it up again")
        if self._r.account_tokens.consume_by_id(tok.id, tok.kind, self._now()) is None:      # exactly one caller wins
            raise AdminError("invalid_or_expired", 400)
        try:
            out = self._apply(a, action, args)
        except Exception:
            self._r.account_tokens.unconsume(tok.id)      # nothing was applied: the link stays usable until it expires
            raise
        return out

    def _apply(self, a: Account, action: str, args: dict) -> dict:
        r, tf = self._r.accounts, self._s.twofactor
        out: dict[str, Any] = {}
        fields = None
        if action == "profile":
            kw = {f: args[f] for f in ("display_name", "username") if f in args and args[f] != getattr(a, f)}
            if kw:
                try:
                    if not r.update_profile(a.id, **kw):
                        raise AdminError("not_found", 404)
                except Conflict:
                    raise AdminError("username_taken", 409, "another account has this username") from None
            fields = list(kw)
            if "username" in kw:
                self._notify("username_changed", r.get(a.id))
        elif action == "password":
            r.set_password_hash(a.id, args["hash"])
            tf.clear_failures(a.id)
            r.bump_session_epoch(a.id)                    # every other browser signs in again
            self._notify("password_changed", r.get(a.id))
            out["signed_out"] = True
        elif action == "totp_on":
            try:
                out["recovery_codes"] = tf.activate(a, args["t"])      # mails "two-factor was enabled"; other browsers sign in again
            except EnrolmentConflict:
                raise AdminError("enrolment_changed", 409, "the setup changed meanwhile: start it again") from None
            out["signed_out"] = True
        elif action == "totp_off":
            tf.reset(a.id)                                # also ends every session; mails "two-factor was turned off"
            out["signed_out"] = True
        elif action == "pw_remove":
            tf.reset(a.id)
            r.set_password_hash(a.id, None)
            r.bump_session_epoch(a.id)
            self._notify("password_removed", r.get(a.id))
            out["signed_out"] = True
        else:
            res = self._s.links.unlink(a, args.get("link_id"), google_required=self._s.auth.google_required())
            if res == "not_found":
                raise AdminError("not_found", 404)
            if res == "needs_credentials":
                raise AdminError("needs_credentials", 409, "set a password and an email address first")
            if res == "last_method":
                raise AdminError("last_sign_in_method", 409, "it would leave the account without a way to sign in")
            self._notify("google_unlinked", r.get(a.id))
        self._audit(a, action, "approved", fields)
        return out
