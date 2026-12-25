"""Phone-approved sign-in endpoints (docs/superpowers/specs/2026-12-25-phone-auth-design.md §3).

Public (the web login page): methods, start, status, resend, cancel, complete. They carry their own proof (the poll secret in
the ``X-Login-Secret`` header, never in the URL, plus the SameSite=Strict binding cookie for web ``complete``/``cancel``), so
they take no cookie-session authority and need no CSRF token. Device: pending, view, decision (standard signed device
requests). Account: the optional mobile number (session, user only). ``DELETE /api/v1/tokens/current``: the bearer revokes
itself (the extension's Sign out)."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, make_response, request, session

from ..db.repos import Conflict, NumberConflict
from ..deviceauth import failure_limiter, require_device
from ..identity import verify_password
from ..phoneauth import (APPROVED_WINDOW_S, CODE_WINDOW_S, REQUEST_TTL_S, TERMINAL, PhoneAuthError,
                         PhoneAuthService)
from ..pairing import NUMBER_ELSEWHERE_MESSAGE
from ..ratelimit import client_key, rate_limit
from .admin import (Services, _public, abort_json, enforce_csrf, forbid_admin, resolve_principal,
                    start_session)

SECRET_HEADER = "X-Login-Secret"
# The binding cookie only ties the browser to its request; how long each step stays redeemable is the server's request state
# (approval within 120 s, complete within 60 s of it, a TOTP code within the 300 s code window). Every verified step's answer
# (status poll, the totp_required answer of complete) re-issues it, so the cookie never expires before the step does
# (review M2, user ruling: the code is judged when it arrives, not by how long ago the account was identified).
COOKIE_TTL_S = REQUEST_TTL_S + APPROVED_WINDOW_S      # 180 s, re-issued by every verified status poll
CODE_COOKIE_TTL_S = CODE_WINDOW_S + APPROVED_WINDOW_S  # outlives the code window: a late code gets 410 expired, not 403


def binding_cookie_name(public_url: str) -> str:
    return "__Host-smsgw_plogin" if public_url.lower().startswith("https://") else "smsgw_plogin"


# ---- the steps shared by the web routes below and the extension's /oauth/phone/* routes (api/oauth.py, spec 2026-12-26 §9.1):
# one copy of the rate limits, the identifier parsing and the error mapping, whatever the client kind ----

def phone_error(e: PhoneAuthError):
    resp = make_response(jsonify(error=e.code), e.status)
    if e.retry_after:
        resp.headers["Retry-After"] = str(e.retry_after)
    return resp


def login_secret():
    return request.headers.get(SECRET_HEADER)         # a query-string copy is ignored on purpose (D11)


def require_phone_signin(svc: PhoneAuthService) -> None:
    if not svc.enabled():
        abort_json(404, "phone_signin_disabled")


def start_limits(services: Services) -> None:
    ip = client_key()
    rate_limit(services, f"pa:start:ip:{ip}", 10, 60)
    rate_limit(services, f"pa:start:iph:{ip}", 60, 3600)


def start_request(services: Services, svc: PhoneAuthService, client: str, identifier, label=None, grant=None):
    """Parses the identifier, applies its per-identifier limit (shared by every client kind) and starts the request.
    -> (body, binding). Raises PhoneAuthError."""
    ident = svc.parse_identifier(identifier)
    rate_limit(services, f"pa:start:id:{ident.bucket}", 5, 900)
    return svc.start(ident, client, label, request.remote_addr or "?", request.headers.get("User-Agent"), grant=grant)


def status_request(services: Services, svc: PhoneAuthService, request_id, client: str):
    """-> (body, the request once its id and secret checked out, else None). Raises PhoneAuthError."""
    rate_limit(services, f"pa:status:ip:{client_key()}", 240, 60)
    seen = []

    def gate(req):
        rate_limit(services, f"pa:status:req:{req.id}", 60, 60)
        seen.append(req)
    body = svc.status(request_id, login_secret(), gate=gate, client=client)
    return body, (seen[0] if seen else None)


def complete_limits(services: Services):
    """The complete step's limit and JSON-only rule; returns the 415 response or None."""
    rate_limit(services, f"pa:complete:ip:{client_key()}", 10, 60)
    if not request.is_json:
        return jsonify(error="unsupported_media_type"), 415      # forces a CORS preflight (login CSRF, §7)
    return None


def json_body() -> dict:
    b = request.get_json(silent=True)
    return b if isinstance(b, dict) else {}


def make_phoneauth_blueprint(services: Services, svc: PhoneAuthService, google_ready=lambda: False) -> Blueprint:
    bp = Blueprint("v1_phoneauth", __name__)
    cookie = binding_cookie_name(services.settings.public_url)
    secure = services.settings.public_url.lower().startswith("https://")

    _err, _secret = phone_error, login_secret

    def _require_enabled():
        require_phone_signin(svc)

    def _set_cookie(resp, value, max_age=COOKIE_TTL_S):
        resp.set_cookie(cookie, value, max_age=max_age, path="/", secure=secure, httponly=True, samesite="Strict")

    def _clear_cookie(resp):
        resp.delete_cookie(cookie, path="/", secure=secure, httponly=True, samesite="Strict")

    # ---------------- public ----------------
    @bp.get("/api/v1/auth/methods")
    def methods():
        return jsonify(password=True, google=bool(google_ready()), phone=svc.enabled())

    @bp.post("/api/v1/auth/phone/start")
    def start():
        _require_enabled()
        if not services.accounts.has_admin():
            return jsonify(error="setup_required"), 409
        start_limits(services)
        b = json_body()
        client, label = b.get("client"), b.get("label")
        if client != "web":      # the extension signs in by OAuth only (spec 2026-12-26 §6.2 as amended)
            return jsonify(error="bad_client"), 422
        if label is not None:        # a label was the extension's text for the phone screen; web shows none
            return jsonify(error="bad_label"), 422
        try:
            body, binding = start_request(services, svc, client, b.get("identifier"))
        except PhoneAuthError as e:
            return _err(e)
        resp = make_response(jsonify(body))
        if binding:
            _set_cookie(resp, binding)
        return resp

    @bp.get("/api/v1/auth/phone/<request_id>/status")
    def status(request_id):
        _require_enabled()
        try:
            body, req = status_request(services, svc, request_id, "web")
        except PhoneAuthError as e:
            return _err(e)
        resp = make_response(jsonify(body))
        binding = request.cookies.get(cookie)
        if body["status"] not in TERMINAL and req is not None and svc.binding_matches(req, binding):
            _set_cookie(resp, binding, CODE_COOKIE_TTL_S if body["status"] == "awaiting_code" else COOKIE_TTL_S)
        return resp

    @bp.post("/api/v1/auth/phone/<request_id>/resend")
    def resend(request_id):
        _require_enabled()
        rate_limit(services, f"pa:resend:ip:{client_key()}", 30, 60)
        try:
            return jsonify(svc.resend(request_id, _secret()))
        except PhoneAuthError as e:
            return _err(e)

    @bp.post("/api/v1/auth/phone/<request_id>/cancel")
    def cancel(request_id):
        _require_enabled()
        rate_limit(services, f"pa:cancel:ip:{client_key()}", 60, 60)
        try:       # the binding cookie is kept (it expires by itself), so a repeated cancel answers the same
            return jsonify(svc.cancel(request_id, _secret(), request.cookies.get(cookie)))
        except PhoneAuthError as e:
            return _err(e)

    @bp.post("/api/v1/auth/phone/<request_id>/complete")
    def complete(request_id):
        _require_enabled()
        if (bad := complete_limits(services)) is not None:
            return bad
        try:
            res = svc.complete(request_id, _secret(), request.cookies.get(cookie), json_body())
        except PhoneAuthError as e:
            return _err(e)
        if res.kind == "totp":
            resp = make_response(jsonify(res.body))
            if request.cookies.get(cookie):          # web only (complete just checked the binding): live through the code step
                _set_cookie(resp, request.cookies[cookie], CODE_COOKIE_TTL_S)
            return resp
        csrf = start_session(res.account)
        session["amr"] = "phone"
        resp = make_response(jsonify(account=_public(res.account), csrf_token=csrf, **(res.body or {})))
        _clear_cookie(resp)
        return resp

    @bp.delete("/api/v1/tokens/current")
    def revoke_current():
        resolve_principal(services)
        enforce_csrf()
        if g.account is None:
            abort_json(401, "authentication required")
        forbid_admin()
        if g.auth_via != "token":
            abort_json(401, "token authentication required")
        services.repos.tokens.revoke(g.api_token.id)
        return jsonify(ok=True)

    # ---------------- device ----------------
    dauth = require_device(services.device_auth, services.now, on_failure=failure_limiter(services))

    @bp.get("/api/v1/device/auth/pending")
    @dauth
    def device_pending():
        if not svc.enabled():
            return jsonify(requests=[])
        return jsonify(requests=svc.pending_for_device(g.device))

    @bp.get("/api/v1/device/auth/<request_id>")
    @dauth
    def device_view(request_id):
        if not svc.enabled():
            return jsonify(error="not_found"), 404
        try:
            return jsonify(svc.device_view(g.device, request_id))
        except PhoneAuthError as e:
            return _err(e)

    @bp.post("/api/v1/device/auth/<request_id>/decision")
    @dauth
    def device_decision(request_id):
        rate_limit(services, f"pa:decision:dev:{g.device.id}", 30, 60)
        if not svc.enabled():
            return jsonify(error="not_found"), 404
        try:
            return jsonify(svc.decide(g.device, request_id, request.get_json(silent=True)))
        except PhoneAuthError as e:
            return _err(e)

    # ---------------- account mobile (session, user) ----------------
    def _account():
        resolve_principal(services)
        enforce_csrf()
        if g.auth_via != "session":
            abort_json(401, "authentication required")
        forbid_admin()
        return services.repos.accounts.get(g.account.id)

    def _reauth(acct, b):
        """Password + (TOTP or recovery code when two-factor is on), with the shared lockout (as the email change)."""
        tf = services.twofactor
        denied = (jsonify(error="invalid_credentials"), 403)
        if not tf.reserve(acct):
            return denied
        pw = b.get("password")
        if not isinstance(pw, str) or not acct.password_hash or not verify_password(pw, acct.password_hash):
            return denied
        if acct.totp_enabled and not tf.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"),
                                              reserved=True).ok:
            return denied
        tf.clear_failures(acct.id)
        return None

    def _body():
        b = request.get_json(silent=True)
        return b if isinstance(b, dict) else {}

    @bp.get("/api/v1/account/mobile")
    def mobile_get():
        return jsonify(svc.account_summary(_account()))

    @bp.put("/api/v1/account/mobile")
    def mobile_put():
        acct = _account()
        b = _body()
        if (err := _reauth(acct, b)) is not None:
            return err
        rate_limit(services, f"mobile:acct:{acct.id}", 5, 3600)
        try:
            e164 = svc.set_account_mobile(acct, b.get("mobile"))
        except ValueError:
            return jsonify(error="invalid", detail="a valid mobile number is required"), 422
        except (NumberConflict, Conflict) as e:
            # Task 74b: a number registered on another account (as a phone's SIM or its mobile field): refused, the admin is told
            # (audit), the holder's phone gets a notice. One generic answer whoever holds it, and nothing about who.
            if isinstance(e, NumberConflict) and services.conflicts is not None:
                services.conflicts.refused(acct.id, e.holders, "mobile")
            return jsonify(error="number_registered_elsewhere", message=NUMBER_ELSEWHERE_MESSAGE), 409
        services.audit.record(acct.id, "account.mobile.set", "account", acct.id)
        return jsonify(svc.account_summary(services.repos.accounts.get(acct.id)) | {"mobile": e164})

    @bp.delete("/api/v1/account/mobile")
    def mobile_delete():
        acct = _account()
        if (err := _reauth(acct, _body())) is not None:
            return err
        svc.clear_account_mobile(acct)
        services.audit.record(acct.id, "account.mobile.clear", "account", acct.id)
        return jsonify(svc.account_summary(services.repos.accounts.get(acct.id)))

    return bp


__all__ = ["make_phoneauth_blueprint", "binding_cookie_name", "SECRET_HEADER", "REQUEST_TTL_S", "phone_error", "login_secret",
           "require_phone_signin", "start_limits", "start_request", "status_request", "complete_limits", "json_body"]
