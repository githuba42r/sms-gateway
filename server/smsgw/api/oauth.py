"""Extension OAuth endpoints (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §3.3, §9.1).

Every extension token is authorised on the registered phone (user ruling; the browser-window ``/oauth/authorize`` consent route
was removed). The phone grant, public JSON routes with no session, CSRF or token: ``POST /oauth/phone/start``, ``GET
/oauth/phone/<id>/status``, ``POST /oauth/phone/<id>/cancel`` and ``POST /oauth/phone/<id>/complete`` are the web phone sign-in
(``smsgw/phoneauth.py``: the same service, limits and caps, through the step helpers of ``api/v1_phoneauth.py``) with client kind
``oauth``; ``complete`` answers a one-time authorization code (redirect ``urn:smsgw:phone``) instead of a session. ``POST
/oauth/token`` (public, JSON, proof of key possession) exchanges the code for a key-bound extension token."""
from __future__ import annotations

from flask import Blueprint, jsonify, make_response, request

from ..keyproof import request_paths
from ..oauth import OAuthService, OAuthTokenError, parse_phone_start
from ..phoneauth import PhoneAuthError, PhoneAuthService
from ..ratelimit import client_key, rate_limit
from .admin import Services
from .v1_phoneauth import (complete_limits, json_body, login_secret, phone_error, require_phone_signin, start_limits,
                           start_request, status_request)


def make_oauth_blueprint(services: Services, svc: OAuthService, phone: PhoneAuthService) -> Blueprint:
    bp = Blueprint("oauth", __name__)

    @bp.post("/oauth/token")
    def token():
        rate_limit(services, f"oauth:token:ip:{client_key()}", 30, 60)
        raw = request.get_data(cache=True)
        try:
            body = svc.redeem(request.get_json(silent=True), request.headers, request_paths(request), raw)
            resp = make_response(jsonify(body), 200)
        except OAuthTokenError as e:
            resp = make_response(jsonify(error=e.error), e.status)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Pragma"] = "no-cache"
        return resp

    # ---------------- the phone grant (§9.1) ----------------
    @bp.post("/oauth/phone/start")
    def phone_start():
        require_phone_signin(phone)
        if not services.accounts.has_admin():
            return jsonify(error="setup_required"), 409
        start_limits(services)
        b = json_body()
        try:
            grant = parse_phone_start(b)
        except OAuthTokenError as e:
            return jsonify(error=e.error), e.status
        try:
            body, _ = start_request(services, phone, "oauth", b.get("identifier"), grant.label,
                                    (grant.code_challenge, grant.key_thumbprint))
        except PhoneAuthError as e:
            return phone_error(e)
        return jsonify(body)

    @bp.get("/oauth/phone/<request_id>/status")
    def phone_status(request_id):
        require_phone_signin(phone)
        try:
            body, _ = status_request(services, phone, request_id, "oauth")
        except PhoneAuthError as e:
            return phone_error(e)
        return jsonify(body)

    @bp.post("/oauth/phone/<request_id>/cancel")
    def phone_cancel(request_id):
        require_phone_signin(phone)
        rate_limit(services, f"pa:cancel:ip:{client_key()}", 60, 60)
        try:
            return jsonify(phone.cancel(request_id, login_secret(), None, client="oauth"))
        except PhoneAuthError as e:
            return phone_error(e)

    @bp.post("/oauth/phone/<request_id>/complete")
    def phone_complete(request_id):
        require_phone_signin(phone)
        if (bad := complete_limits(services)) is not None:
            return bad
        try:
            res = phone.complete(request_id, login_secret(), None, json_body(), client="oauth")
        except PhoneAuthError as e:
            return phone_error(e)
        if res.kind == "totp":
            return jsonify(res.body)
        req = res.request
        body = svc.phone_code(res.account.id, req.code_challenge, req.key_thumbprint, req.label)
        return jsonify(**body, **(res.body or {}))

    return bp


__all__ = ["make_oauth_blueprint"]
