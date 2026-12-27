"""Account lifecycle endpoints: outgoing-email settings (admin), invitations, email verification, TOTP email
recovery, forgotten-password reset. Session endpoints need CSRF like every other session API; the token-authenticated public endpoints
(`PUBLIC_ENDPOINTS`) are exempt because the one-time token in the body, not a cookie, is the credential."""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

from flask import Blueprint, g, jsonify, make_response, request, session

from ..adminops import AdminError
from ..db.repos import Conflict, EmailTaken
from ..identity import AccountService
from ..invites import meta_of, user_view
from ..ownchanges import OwnChanges
from ..mail import DEFAULT_PORTS, LOCAL_HOSTS, SECURITIES, check_header, mask_email, normalise_email
from ..ratelimit import client_key, rate_limit
from .admin import (Services, abort_json, enforce_csrf, require_admin_session, resolve_principal,
                    revoke_sessions, start_session)

log = logging.getLogger(__name__)
audit = logging.getLogger("smsgw.audit")

# Token-authenticated endpoints: the one-time token in the body is the credential, so they need no CSRF token
# (a signed-in admin opening an invitation link in the same browser must still be able to use it).
PUBLIC_ENDPOINTS: set[str] = {"invite_accept", "invite_claim", "invite_claim_clear", "verify_email", "totp_email_recovery", "totp_recover",
                              "password_reset_request", "password_reset_complete", "approve_info", "approve_decide"}
INVALID_LINK = {"error": "invalid_or_expired", "detail": "this link is invalid, already used or has expired"}
RESET_SENT = {"ok": True, "message": "If an account with a verified email address matches, a link to reset the password "
                                     "has been sent to it. It is valid for 30 minutes."}


def _clean(value: Any, name: str, *, maxlen: int, required: bool = False) -> str:
    if value is None or value == "":
        if required:
            raise ValueError(f"{name} required")
        return ""
    if not isinstance(value, str) or len(value) > maxlen:
        raise ValueError(f"{name} invalid")
    try:
        check_header(name, value)
    except ValueError:
        raise ValueError(f"{name} invalid") from None
    if any(ch.isspace() for ch in value) and name == "host":
        raise ValueError("host invalid")
    return value


def make_lifecycle_blueprint(services: Services) -> Blueprint:
    bp = Blueprint("v1_lifecycle", __name__)
    mail = services.mail

    @bp.before_request
    def _auth():
        resolve_principal(services)
        endpoint = (request.endpoint or "").split(".")[-1]
        if endpoint not in PUBLIC_ENDPOINTS:
            enforce_csrf()

    def _admin():
        return require_admin_session()

    def _body() -> dict:
        b = request.get_json(silent=True)
        return b if isinstance(b, dict) else {}

    # ---------------- outgoing email settings (admin) ----------------
    @bp.get("/api/v1/admin/email")
    def email_get():
        _admin()
        return jsonify(mail.describe())

    @bp.put("/api/v1/admin/email")
    def email_put():
        _admin()
        b = _body()
        try:
            host = _clean(b.get("host"), "host", maxlen=255, required=True)
            security = b.get("security") or "starttls"
            if security not in SECURITIES:
                raise ValueError("security must be starttls, ssl or none")
            port = b.get("port")
            if port in (None, ""):
                port = DEFAULT_PORTS[security]
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError("port must be 1-65535")
            user = _clean(b.get("user"), "user", maxlen=255)
            normalise_email(b.get("from"))
            sender = b["from"].strip()           # shown as typed; only comparisons are case-folded
            pw = b.get("password")
            if pw is not None:
                pw = _clean(pw, "password", maxlen=1024)
            if (security == "none" and user and not services.settings.smtp_allow_insecure_auth
                    and host.strip().lower() not in LOCAL_HOSTS):
                raise ValueError("credentials without TLS are only allowed for a local host "
                                 "(or set SMTP_ALLOW_INSECURE_AUTH=true)")
        except ValueError as e:
            return jsonify(error="invalid", detail=str(e)), 422
        mail.update(host=host, port=port, user=user, sender=sender, security=security, password=pw)
        audit.info("smtp settings updated by account %s", g.account.id)
        services.audit.record(g.account.id, "settings.email.update", "settings", "email",
                              "fields=host,port,user,from,security" + (",password" if pw is not None else ""))
        return jsonify(mail.describe())

    @bp.delete("/api/v1/admin/email")
    def email_delete():
        _admin()
        mail.clear()
        audit.info("smtp settings override removed by account %s", g.account.id)
        services.audit.record(g.account.id, "settings.email.delete", "settings", "email")
        return jsonify(mail.describe())

    @bp.post("/api/v1/admin/email/test")
    def email_test():
        _admin()
        rate_limit(services, f"mailtest:acct:{g.account.id}", 5, 600)
        try:
            to = normalise_email(_body().get("to"))
        except ValueError:
            return jsonify(error="invalid", detail="a valid recipient address is required"), 422
        if not mail.configured():
            return jsonify(error="smtp_not_configured"), 409
        try:
            mail.send_now(to, "[SMS Gateway] Test email",
                          "This is a test message from your SMS Gateway. Outgoing email works.\n")
        except Exception as e:  # noqa: BLE001  (type only: server replies can echo addresses/credentials)
            log.warning("mail: test email failed: %s", type(e).__name__)
            return jsonify(error="smtp_failed", detail=type(e).__name__), 502
        return jsonify(ok=True)

    # ---------------- public, token-authenticated ----------------
    @bp.post("/api/v1/auth/invite/accept")
    def invite_accept():
        rate_limit(services, f"token:ip:{client_key()}", 30, 60)
        b = _body()
        if services.auth.google_required():
            # Google sign-in required (spec §3.4): a user invitation is accepted with Google only (nothing is consumed);
            # an administrator invitation keeps the password
            target = services.lifecycle.claim_target(b.get("token"))
            if target is not None and target[0].role != "admin":
                return jsonify(error="google_required", detail="accept this invitation with Google"), 403
        try:
            acct = services.lifecycle.accept_invite(b.get("token"), b.get("password"))
        except ValueError as e:                               # password policy: the token is still valid
            return jsonify(error="invalid_password", detail=str(e)), 400
        if acct is None:
            return jsonify(INVALID_LINK), 400
        return jsonify(account={"id": acct.id, "username": acct.username, "role": acct.role,
                                "status": acct.status, "created_ts": acct.created_ts},
                       csrf_token=start_session(acct))

    @bp.post("/api/v1/auth/invite/claim")
    def invite_claim():
        """The invitation link authorises ONE Google sign-in with any Google account: validates the token is live
        (nothing consumed) and sets the short-lived signed claim cookie the login page and login endpoint use."""
        rate_limit(services, f"inviteclaim:ip:{client_key()}", 20, 3600)
        target = services.lifecycle.claim_target(_body().get("token"))
        if target is None:
            return jsonify(INVALID_LINK), 400
        acct, tok = target
        resp = make_response(jsonify(ok=True, masked_email=mask_email(acct.email), next="/login"))
        services.claims.set(resp, acct.id, tok.id)
        return resp

    @bp.delete("/api/v1/auth/invite/claim")
    def invite_claim_clear():
        resp = make_response(jsonify(ok=True))
        services.claims.clear(resp)
        return resp

    @bp.post("/api/v1/auth/verify-email")
    def verify_email():
        rate_limit(services, f"token:ip:{client_key()}", 30, 60)
        res = services.lifecycle.verify_email(_body().get("token"))
        if res is None:
            return jsonify(INVALID_LINK), 400
        return jsonify(res)

    # ---------------- TOTP email recovery ----------------
    @bp.post("/api/v1/auth/login/totp/email-recovery")
    def totp_email_recovery():
        """Asks for a recovery link. Needs the half-login challenge, i.e. the password step already passed in
        the same attempt. The answer is the same 202 whether or not the account has a verified email and
        whether or not SMTP is set up; rate-limited per IP and (3/hour) per account."""
        rate_limit(services, f"emailrec:ip:{client_key()}", 10, 3600)
        acct, reason = services.twofactor.resolve_challenge(_body().get("challenge"))
        if acct is None:
            return jsonify(error=reason), 401
        rate_limit(services, f"emailrec:acct:{acct.id}", 3, 3600)
        if mail.configured() and acct.email and acct.email_verified:
            services.lifecycle.send_recovery_link(acct, services.twofactor.password_tag(acct))
        return jsonify(ok=True, message="If the account has a verified email address, a recovery link has been sent. "
                                        "It is valid for 30 minutes."), 202

    @bp.post("/api/v1/auth/totp/recover")
    def totp_recover():
        rate_limit(services, f"token:ip:{client_key()}", 30, 60)
        tok = services.lifecycle.tokens.consume(_body().get("token"), ("totp_recover",))
        if tok is None:
            return jsonify(INVALID_LINK), 400
        tf = services.twofactor
        acct = services.repos.accounts.get(tok.account_id)
        bound = meta_of(tok).get("h")
        if (acct is None or acct.status != "active" or not acct.totp_enabled or not isinstance(bound, str)
                or not hmac.compare_digest(bound, tf.password_tag(acct))):
            return jsonify(INVALID_LINK), 400           # password changed / 2FA already off / account gone since
        tf.reset(acct.id, event="totp_recovered")       # disables TOTP and invalidates every recovery code FIRST
        tf.clear_failures(acct.id)
        audit.warning("totp recovered by email link for account %s", acct.id)
        return jsonify(account={"id": acct.id, "username": acct.username, "role": acct.role,
                                "status": acct.status, "created_ts": acct.created_ts},
                       csrf_token=start_session(services.repos.accounts.get(acct.id)),   # the epoch reset() bumped
                       next="/account/security?setup=1")

    # ---------------- forgotten password ----------------
    @bp.post("/api/v1/auth/password-reset/request")
    def password_reset_request():
        """Asks for a reset link by username or email. The answer is the same 200 whether or not an account matches,
        has a password and a verified email, and whether or not SMTP is set up (no account oracle). Rate-limited per IP
        and per identifier; a per-account cap (both identifiers of one account) is applied silently."""
        rate_limit(services, f"pwreset:ip:{client_key()}", 10, 3600)
        ident = _body().get("identifier")
        if not isinstance(ident, str) or not ident.strip() or len(ident) > 254:
            return jsonify(error="invalid", detail="a username or email address is required"), 422
        rate_limit(services, "pwreset:id:" + hashlib.sha256(ident.strip().lower().encode()).hexdigest()[:32], 3, 3600)
        acct = services.lifecycle.find_for_reset(ident)
        if (mail.configured() and services.lifecycle.password_resettable(acct)
                and services.limiter.allow(f"pwreset:acct:{acct.id}", 3, 3600)):
            services.lifecycle.send_password_reset(acct)
        return jsonify(RESET_SENT)

    @bp.post("/api/v1/auth/password-reset/complete")
    def password_reset_complete():
        """Sets a new password from the emailed link. With two-factor on, the authenticator (or a recovery) code is
        needed too, from the shared login lockout window; a wrong code leaves the link usable. Every session of the
        account ends (also the browser doing the reset: it signs in again)."""
        rate_limit(services, f"token:ip:{client_key()}", 30, 60)
        b = _body()
        target = services.lifecycle.password_reset_target(b.get("token"))
        if target is None:
            return jsonify(INVALID_LINK), 400
        acct, tok = target
        new = b.get("new_password")
        if not isinstance(b.get("confirm_password"), str) or b.get("confirm_password") != new:
            return jsonify(error="password_mismatch", detail="the two new passwords differ"), 422
        try:
            AccountService.check_password(new)
        except ValueError as e:
            return jsonify(error="invalid_password", detail=str(e)), 422
        tf = services.twofactor
        if acct.totp_enabled:
            code, rec = b.get("code"), b.get("recovery_code")
            if not (isinstance(code, str) and code.strip()) and not (isinstance(rec, str) and rec.strip()):
                return jsonify(error="totp_required", detail="enter the code from your authenticator app"), 401
            if not tf.reserve(acct) or not tf.check(acct.id, code=code, recovery_code=rec, reserved=True).ok:
                return jsonify(error="invalid_code"), 403
        if not services.lifecycle.consume_password_reset(tok):
            return jsonify(INVALID_LINK), 400
        services.lifecycle.finish_password_reset(acct, new)
        tf.clear_failures(acct.id)
        revoke_sessions(services, acct.id, keep_current=False)      # every browser, this one too if it was signed in
        audit.warning("password reset by email link for account %s", acct.id)
        services.audit.record(acct.id, "account.password.reset", "user", acct.id, "via=email")
        return jsonify(ok=True, next="/login")

    # ---------------- the user's own changes, approved by an emailed link (ownchanges.py) ----------------
    # The link page (GET /approve/<token>) changes nothing; the token (sent to the account's verified address) travels in the body.
    # No session is needed: the link is the proof. POST .../approve/info only reads; POST .../approve applies or drops the change.
    # Each token works once and lives 8 hours.
    changes = OwnChanges(services)

    def _approval():
        """(account, token, action, args) behind the body's token, else None. The caller answers INVALID_LINK."""
        rate_limit(services, f"token:ip:{client_key()}", 30, 60)
        return changes.target(_body().get("token"))

    @bp.post("/api/v1/account/approve/info")
    def approve_info():
        target = _approval()
        if target is None:
            return jsonify(INVALID_LINK), 400
        a, tok, action, args = target
        return jsonify(changes.describe(a, tok, action, args))

    @bp.post("/api/v1/account/approve")
    def approve_decide():
        """{token, decision: "approve" | "decline"}. Approving applies the change (turning two-factor on answers with the
        recovery codes, once); declining drops it. A browser signed in to this very account stays signed in when the change
        ended the other sessions; every other browser of the account must sign in again."""
        target = _approval()
        if target is None:
            return jsonify(INVALID_LINK), 400
        a, tok, action, args = target
        decision = _body().get("decision")
        if decision not in ("approve", "decline"):
            return jsonify(error="invalid", detail="decision must be approve or decline"), 422
        rate_limit(services, f"approve:tok:{tok.id}", 10, 600)
        try:
            out = changes.decide(a, tok, action, args, decision)
        except AdminError as e:
            if e.code == "invalid_or_expired":
                return jsonify(INVALID_LINK), 400
            return jsonify(error=e.code, **({"detail": e.detail} if e.detail else {})), e.status
        if out.get("signed_out") and g.get("auth_via") == "session" and g.account.id == a.id:
            session["epoch"] = services.repos.accounts.get(a.id).session_epoch      # this browser stays signed in
        if decision == "approve":
            audit.warning("%s approved by emailed link for account %s", action, a.id)
        return jsonify(ok=True, decision=decision, action=action, **{k: v for k, v in out.items() if k in ("recovery_codes", "signed_out")})

    # ---------------- admin action ----------------
    @bp.post("/api/v1/admin/users/<account_id>/disable-totp")
    def users_disable_totp(account_id):
        admin = _admin()
        acct = services.repos.accounts.get(account_id)
        if acct is None:
            return jsonify(error="not found"), 404
        was = bool(acct.totp_enabled)
        services.twofactor.reset(account_id)
        audit.warning("totp disabled for account %s by admin %s (was_enabled=%s)", account_id, admin.id, was)
        services.audit.record(admin.id, "user.disable_totp", "user", account_id, f"was_enabled={was}")
        return jsonify(ok=True, was_enabled=was)

    # ---------------- invitations (admin) ----------------
    def _invite_result(acct, link):
        out = {"id": acct.id, "emailed": link is None}
        if link is not None:
            out["invite_link"] = link        # only when no email could be sent; never stored in plaintext
        return out

    @bp.post("/api/v1/admin/users")
    def users_create():
        admin = _admin()
        rate_limit(services, f"invite:acct:{admin.id}", 30, 3600)
        b = _body()
        try:
            acct, link = services.lifecycle.invite(b.get("username"), b.get("email"), b.get("role") or "user")
        except ValueError as e:
            return jsonify(error="invalid", detail=str(e)), 422
        except EmailTaken:
            return jsonify(error="email_taken"), 409
        except Conflict:
            return jsonify(error="username taken"), 409
        audit.info("account %s invited by admin %s", acct.id, admin.id)
        services.audit.record(admin.id, "user.invite", "user", acct.id, f"role={acct.role}")
        return jsonify(_invite_result(acct, link)), 201

    @bp.post("/api/v1/admin/users/<account_id>/resend-invite")
    def users_resend(account_id):
        admin = _admin()
        rate_limit(services, f"invite:acct:{admin.id}", 30, 3600)
        res = services.lifecycle.resend(account_id)
        if res is None:
            acct = services.repos.accounts.get(account_id)
            return (jsonify(error="not found"), 404) if acct is None else (jsonify(error="not_invited"), 409)
        audit.info("invitation for account %s resent by admin %s", account_id, admin.id)
        services.audit.record(admin.id, "user.invite_resend", "user", account_id)
        return jsonify(_invite_result(*res))

    @bp.delete("/api/v1/admin/users/<account_id>/invite")
    def users_revoke(account_id):
        admin = _admin()
        res = services.lifecycle.revoke(account_id)
        if res is None:
            return jsonify(error="not found"), 404
        if res is False:
            return jsonify(error="not_invited", detail="only invitations that were not accepted can be revoked"), 409
        audit.info("invitation for account %s revoked by admin %s", account_id, admin.id)
        services.audit.record(admin.id, "user.invite_revoke", "user", account_id)
        return jsonify(ok=True)

    return bp
