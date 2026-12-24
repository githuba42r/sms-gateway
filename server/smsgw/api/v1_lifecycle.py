"""Account lifecycle endpoints: outgoing-email settings (admin), invitations, email verification, TOTP email
recovery. Session endpoints need CSRF like every other session API; the token-authenticated public endpoints
(`PUBLIC_ENDPOINTS`) are exempt because the one-time token in the body, not a cookie, is the credential."""
from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, g, jsonify, request

from ..db.repos import Conflict, EmailTaken
from ..invites import user_view
from ..mail import DEFAULT_PORTS, SECURITIES, check_header, normalise_email
from ..ratelimit import client_key, rate_limit
from .admin import Services, abort_json, enforce_csrf, resolve_principal, start_session

log = logging.getLogger(__name__)
audit = logging.getLogger("smsgw.audit")

# Token-authenticated endpoints: the one-time token in the body is the credential, so they need no CSRF token
# (a signed-in admin opening an invitation link in the same browser must still be able to use it).
PUBLIC_ENDPOINTS: set[str] = {"invite_accept", "verify_email"}
INVALID_LINK = {"error": "invalid_or_expired", "detail": "this link is invalid, already used or has expired"}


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
        if g.auth_via != "session":
            abort_json(401, "authentication required")
        if g.account.role != "admin":
            abort_json(403, "admin only")
        return g.account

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
            sender = normalise_email(b.get("from"))
            pw = b.get("password")
            if pw is not None:
                pw = _clean(pw, "password", maxlen=1024)
        except ValueError as e:
            return jsonify(error="invalid", detail=str(e)), 422
        mail.update(host=host, port=port, user=user, sender=sender, security=security, password=pw)
        audit.info("smtp settings updated by account %s", g.account.id)
        return jsonify(mail.describe())

    @bp.delete("/api/v1/admin/email")
    def email_delete():
        _admin()
        mail.clear()
        audit.info("smtp settings override removed by account %s", g.account.id)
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
        try:
            acct = services.lifecycle.accept_invite(b.get("token"), b.get("password"))
        except ValueError as e:                               # password policy: the token is still valid
            return jsonify(error="invalid_password", detail=str(e)), 400
        if acct is None:
            return jsonify(INVALID_LINK), 400
        return jsonify(account={"id": acct.id, "username": acct.username, "role": acct.role,
                                "status": acct.status, "created_ts": acct.created_ts},
                       csrf_token=start_session(acct))

    @bp.post("/api/v1/auth/verify-email")
    def verify_email():
        rate_limit(services, f"token:ip:{client_key()}", 30, 60)
        res = services.lifecycle.verify_email(_body().get("token"))
        if res is None:
            return jsonify(INVALID_LINK), 400
        return jsonify(res)

    # ---------------- invitations (admin) ----------------
    @bp.get("/api/v1/admin/users")
    def users_list():
        _admin()
        return jsonify(users=[user_view(a) for a in services.repos.accounts.list_all()],
                       smtp_configured=mail.configured())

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
        return jsonify(ok=True)

    return bp
