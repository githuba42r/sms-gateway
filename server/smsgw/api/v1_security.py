"""Session-only account security endpoints: TOTP enrolment, disable, recovery-code regeneration, password, email, profile.

Owner ruling 2026-12-27: with a verified email address and working outgoing mail (``OwnChanges.by_email``), a change of the name,
username, password, two-factor (on / off) or the local password needs NO current password and NO authenticator code: the route
answers ``202 {pending: true, email: masked address, expires_in: 28800}`` and the change is applied only when the person
approves the emailed link (ownchanges.py, /approve/<token>); an unapproved change is dropped after 8 hours. Without a verified
address or outgoing mail the change keeps its password (+ code) authorisation and is applied at once (200)."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request, session

from ..db.repos import Conflict
from ..identity import AccountService, verify_password
from ..adminops import AdminError
from ..invites import EMAIL_CHANGE_TTL_S
from ..mail import mask_email, normalise_email
from ..notify import SecurityNotifier
from ..ownchanges import OwnChanges
from ..ratelimit import rate_limit
from ..twofactor import EnrolmentConflict
from .admin import Services, abort_json, enforce_csrf, resolve_principal, revoke_sessions


def make_security_blueprint(services: Services) -> Blueprint:
    bp = Blueprint("v1_security", __name__)
    ANY_ACCOUNT = {"sessions_revoke", "profile_update"}      # also for Google-linked accounts
    tf = services.twofactor
    accounts = services.repos.accounts
    notify = SecurityNotifier(services.mail, services.settings)
    own = OwnChanges(services)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        if g.auth_via != "session":
            abort_json(401, "authentication required")
        rate_limit(services, f"totp:acct:{g.account.id}", 30, 60)
        if not tf.is_local(g.account) and (request.endpoint or "").split(".")[-1] not in ANY_ACCOUNT:
            abort_json(404, "not_applicable")        # Firebase accounts: Google handles 2FA

    def _body() -> dict:
        b = request.get_json(silent=True)
        return b if isinstance(b, dict) else {}

    def _fresh():
        return accounts.get(g.account.id)

    def _pending(acct, action, args, *, fields=None, **extra):
        """The change waits for the emailed link: (202 {pending, email, expires_in}), or the refusal. Not applied here."""
        try:
            out = own.propose(acct, action, args, fields=fields)
        except AdminError as e:
            return jsonify(error=e.code, **({"detail": e.detail} if e.detail else {})), e.status
        return jsonify(**out, **extra), 202

    def _refused(e: AdminError):
        return jsonify(error=e.code, **({"detail": e.detail} if e.detail else {})), e.status

    def _reauth(b: dict):
        """Password + current code (or a recovery code: the lost-device path). One attempt is reserved up
        front from the shared login lockout window. Returns an error response or None."""
        acct = _fresh()
        denied = (jsonify(error="invalid_credentials"), 403)
        if not tf.reserve(acct):
            return denied
        pw = b.get("password")
        if not isinstance(pw, str) or not verify_password(pw, acct.password_hash):
            return denied
        if not acct.totp_enabled:
            tf.clear_failures(acct.id)
            return jsonify(error="not_enabled"), 409
        if not tf.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"), reserved=True).ok:
            return denied
        tf.clear_failures(acct.id)
        return None

    @bp.get("/api/v1/account/security")
    def security():
        return jsonify(tf.status(_fresh()))

    @bp.post("/api/v1/account/totp/begin")
    def begin():
        acct = _fresh()
        if acct.totp_enabled:
            return jsonify(error="already_enabled"), 409
        secret, uri = tf.begin(acct)
        return jsonify(secret=secret, otpauth_uri=uri)        # nothing is active until /confirm

    @bp.post("/api/v1/account/totp/confirm")
    def confirm():
        acct = _fresh()
        if acct.totp_enabled or not acct.totp_secret_enc:
            return jsonify(error="no_pending_enrolment"), 409
        code = _body().get("code")
        try:
            step = tf.verify_pending(acct, code) if isinstance(code, str) else None
        except EnrolmentConflict:
            return jsonify(error="enrolment_changed", detail="start the setup again"), 409
        if step is None:
            return jsonify(error="invalid_code"), 422
        if own.by_email(acct):
            # the code proved the device (it is not a password); the enrolment secret stays pending and nothing is on until the
            # emailed link is approved (the approval page then shows the recovery codes once)
            return _pending(acct, "totp_on", {"s": tf.enrolment_tag(acct), "t": step})
        try:
            codes = tf.activate(acct, step)
        except EnrolmentConflict:
            return jsonify(error="enrolment_changed", detail="start the setup again"), 409
        _keep_this_session()
        return jsonify(recovery_codes=codes)                  # shown once

    def _keep_this_session():
        """A 2FA or password change bumped the session epoch (every browser signs in again): this browser, which
        proved the password (+ code) just now, stays signed in under the new epoch."""
        session["epoch"] = _fresh().session_epoch

    @bp.post("/api/v1/account/totp/disable")
    def disable():
        if own.by_email(_fresh()):
            acct = _fresh()
            if not acct.totp_enabled:
                return jsonify(error="not_enabled"), 409
            return _pending(acct, "totp_off", {})
        err = _reauth(_body())
        if err:
            return err
        tf.reset(g.account.id)
        _keep_this_session()
        return jsonify(ok=True)

    # ---- Task 71 (L3): sessions and password ----
    @bp.post("/api/v1/account/sessions/revoke")
    def sessions_revoke():
        """Signs out every OTHER browser of this account (their cookies stop working at once); this one stays."""
        revoke_sessions(services, g.account.id, keep_current=True)
        services.audit.record(g.account.id, "account.sessions.revoke", "user", g.account.id, "via=web")
        return jsonify(ok=True)

    @bp.post("/api/v1/account/password")
    def password_change():
        """Change the own password. With a verified email and working outgoing mail it needs no current password and waits
        for the emailed link (202 pending). Otherwise it needs the current password, plus a TOTP or recovery code when
        two-factor is on, from the shared login lockout window, and applies now: every other browser is signed out, this
        one stays. An optional ``confirm_password`` must equal the new one."""
        b = _body()
        acct = _fresh()
        new = b.get("new_password")
        if "confirm_password" in b and b["confirm_password"] != new:      # optional: the account dialog sends it
            return jsonify(error="password_mismatch", detail="the two new passwords differ"), 422
        try:
            AccountService.check_password(new)
        except ValueError as e:
            return jsonify(error="invalid_password", detail=str(e)), 422
        if own.by_email(acct):
            # only the HASH of the new password is parked in the 8 hour token (never the plaintext)
            return _pending(acct, "password", {"hash": services.accounts.hash_password(new)})
        denied = (jsonify(error="invalid_credentials"), 403)
        if not tf.reserve(acct):
            return denied
        pw = b.get("current_password")
        if not isinstance(pw, str) or not verify_password(pw, acct.password_hash):
            return denied
        if acct.totp_enabled and not tf.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"),
                                              reserved=True).ok:
            return denied
        tf.clear_failures(acct.id)
        accounts.set_password_hash(acct.id, services.accounts.hash_password(new))
        revoke_sessions(services, acct.id, keep_current=True)
        services.audit.record(acct.id, "account.password.change", "user", acct.id, "via=web")
        return jsonify(ok=True)

    @bp.post("/api/v1/account/password/remove")
    def password_remove():
        """Back to Google sign-in only: removes the local password AND two-factor authentication (which protects only that
        password). Needs a linked Google account (else the account would have no way in) and is refused for administrators,
        who always keep local sign-in. By email (202 pending) when possible, else it re-authenticates with the current
        password (+ code when two-factor is on) and applies now."""
        b = _body()
        acct = _fresh()
        try:
            own.check(acct, "pw_remove", {})
        except AdminError as e:
            return _refused(e)
        if own.by_email(acct):
            return _pending(acct, "pw_remove", {})
        denied = (jsonify(error="invalid_credentials"), 403)
        if not tf.reserve(acct):
            return denied
        pw = b.get("current_password")
        if not isinstance(pw, str) or not verify_password(pw, acct.password_hash):
            return denied
        if acct.totp_enabled and not tf.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"),
                                              reserved=True).ok:
            return denied
        tf.clear_failures(acct.id)
        tf.reset(acct.id)
        accounts.set_password_hash(acct.id, None)
        revoke_sessions(services, acct.id, keep_current=True)
        services.audit.record(acct.id, "account.password.remove", "user", acct.id, "via=web")
        return jsonify(ok=True)

    @bp.post("/api/v1/account/totp/recovery-codes")
    def regenerate():
        err = _reauth(_body())
        if err:
            return err
        try:
            return jsonify(recovery_codes=tf.regenerate_recovery_codes(_fresh()))
        except EnrolmentConflict:
            return jsonify(error="conflict", detail="recovery codes changed concurrently; nothing was replaced, retry"), 409

    # ---- profile: display name and username ----
    @bp.put("/api/v1/account/profile")
    def profile_update():
        """The own display name and/or username. With a verified email and working outgoing mail the change needs no password
        and waits for the emailed link (202 pending). Otherwise a rename needs the current password when the account has
        one, plus a TOTP or recovery code when two-factor is on (the shared login lockout); a Google-only account renames
        with its live session alone. The audit entry names the changed fields only."""
        b = _body()
        rate_limit(services, f"profile:acct:{g.account.id}", 10, 300)
        acct = _fresh()
        kw = {}
        try:
            if "display_name" in b:
                kw["display_name"] = AccountService.check_display_name(b["display_name"])
            if "username" in b:
                kw["username"] = AccountService.check_username(b["username"])
        except ValueError as e:
            return jsonify(error="invalid", detail=str(e)), 422
        if not kw:
            return jsonify(error="nothing_to_change", detail="send display_name and/or username"), 400
        changed = [k for k in ("display_name", "username") if k in kw and kw[k] != getattr(acct, k)]
        if changed and own.by_email(acct):
            args = {k: kw[k] for k in changed}
            args["was"] = {k: getattr(acct, k) for k in changed}
            return _pending(acct, "profile", args, fields=changed, changed=changed)
        if "username" in changed and (acct.password_hash or acct.totp_enabled):
            denied = (jsonify(error="invalid_credentials"), 403)
            if not tf.reserve(acct):
                return denied
            pw = b.get("password")
            if acct.password_hash and (not isinstance(pw, str) or not verify_password(pw, acct.password_hash)):
                return denied
            if acct.totp_enabled and not tf.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"),
                                                  reserved=True).ok:
                return denied
            tf.clear_failures(acct.id)
        if changed:
            try:
                accounts.update_profile(acct.id, **{k: kw[k] for k in changed})
            except Conflict:
                return jsonify(error="username_taken"), 409
            services.audit.record(acct.id, "account.profile.update", "user", acct.id, "fields=" + ",".join(changed))
            if "username" in changed:
                notify("username_changed", _fresh())
        a = _fresh()
        return jsonify(ok=True, changed=changed, username=a.username, display_name=a.display_name)

    # ---- account email ----
    @bp.get("/api/v1/account/email")
    def email_get():
        a = _fresh()
        return jsonify(email=a.email, email_verified=a.email_verified, can_verify=services.mail.configured())

    @bp.post("/api/v1/account/email")
    def email_change():
        """Change (or first add) the account email. With a verified current address and working outgoing mail no password is
        needed; otherwise it needs the password, plus a TOTP / recovery code when two-factor is on. The new address gets a
        verification link (8 hours) and nothing changes until it is used; the same 202 answers whether or not the address
        belongs to somebody else."""
        b = _body()
        acct = _fresh()
        if not own.by_email(acct):
            denied = (jsonify(error="invalid_credentials"), 403)
            if not tf.reserve(acct):
                return denied
            pw = b.get("password")
            if not isinstance(pw, str) or not verify_password(pw, acct.password_hash):
                return denied
            if acct.totp_enabled and not tf.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"),
                                                  reserved=True).ok:
                return denied
            tf.clear_failures(acct.id)
        try:
            normalise_email(b.get("new_email"))
        except ValueError:
            return jsonify(error="invalid", detail="a valid email address is required"), 422
        if not services.mail.configured():
            return jsonify(error="smtp_not_configured",
                           detail="outgoing email is not set up, so a new address cannot be verified"), 409
        rate_limit(services, f"emailchg:acct:{acct.id}", 5, 3600)
        services.lifecycle.request_email_change(acct, b["new_email"])
        # pending: the address is the one just typed, masked; the link lives 8 h (EMAIL_CHANGE_TTL_S), like every confirmation link
        return jsonify(ok=True, pending=True, email=mask_email(b["new_email"]), expires_in=EMAIL_CHANGE_TTL_S,
                       message="If the address can be used, a verification link was sent to it. "
                               "Your email stays unchanged until you open it."), 202

    return bp
