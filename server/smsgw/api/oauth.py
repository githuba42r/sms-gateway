"""Extension OAuth endpoints (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §3.1-§3.3).

``GET /oauth/authorize`` (web page, cookie session): validates the request, sends a signed-out browser to
``/login?next=<this URL>`` and shows the consent page. ``POST /oauth/authorize`` (session + the form's CSRF token): Allow ->
``302 redirect_uri?code=&state=``, Deny -> ``redirect_uri?error=access_denied&state=``. A bad ``client_id`` / ``redirect_uri`` is an
error page and never a redirect. ``POST /oauth/token`` (public, JSON, proof of key possession): the code for a key-bound
extension token. Pages: no script, the app-wide strict CSP (frame-ancestors 'none'), plus ``X-Frame-Options: DENY`` and
``Cache-Control: no-store``."""
from __future__ import annotations

import hmac
from urllib.parse import quote

from flask import Blueprint, g, jsonify, make_response, redirect, render_template, request, session

from ..keyproof import request_paths
from ..oauth import (OAuthPageError, OAuthRedirectError, OAuthService, OAuthTokenError, parse_authorize,
                     redirect_url)
from ..ratelimit import client_key, rate_limit
from .admin import Services, resolve_principal

ADMIN_REFUSED = "admin_cannot_use_user_features"


def make_oauth_blueprint(services: Services, svc: OAuthService) -> Blueprint:
    bp = Blueprint("oauth", __name__)

    def _page(template: str, status: int = 200, **ctx):
        resp = make_response(render_template(template, account=None, is_admin=False, **ctx), status)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def _error(status: int, title: str, message: str, code: str = ""):
        return _page("oauth_error.html", status, title=title, message=message, code=code)

    def _bad_client():
        return _error(400, "This sign-in link is not valid",
                      "The request did not come from the SMS Gateway browser extension (unknown client or return address). "
                      "Nothing was shared. Close this window and start the sign-in again from the extension.", "invalid_client")

    def _redirect(url: str):
        resp = redirect(url, code=302)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def _session_account():
        resolve_principal(services)
        return g.account if g.auth_via == "session" else None

    @bp.get("/oauth/authorize")
    def authorize():
        try:
            req = parse_authorize(request.args)
        except OAuthPageError:
            return _bad_client()
        except OAuthRedirectError as e:
            return _redirect(redirect_url(e.redirect_uri, error=e.error, state=e.state))
        acct = _session_account()
        if acct is None:
            nxt = request.full_path[:-1] if request.full_path.endswith("?") else request.full_path
            return _redirect("/login?next=" + quote(nxt, safe=""))
        if acct.role == "admin":
            return _error(403, "Administrators cannot sign in the extension",
                          "Administrator accounts manage the server only. Sign in to the extension with a user account.",
                          ADMIN_REFUSED)
        return _page("oauth_consent.html", req=req, sealed=svc.seal(req, acct.id), csrf_token=session.get("csrf", ""),
                     username=acct.username, scopes=set(req.scopes))

    @bp.post("/oauth/authorize")
    def authorize_decision():
        acct = _session_account()
        if acct is None:
            return _error(401, "Signed out", "Your session has ended. Start the sign-in again from the extension.",
                          "authentication required")
        want, sent = session.get("csrf", ""), request.form.get("csrf_token", "")
        if not want or not isinstance(sent, str) or not hmac.compare_digest(sent, want):
            return _error(403, "This form has expired", "The form could not be verified (invalid CSRF token). "
                          "Start the sign-in again from the extension.", "invalid CSRF token")
        if acct.role == "admin":
            return _error(403, "Administrators cannot sign in the extension",
                          "Administrator accounts manage the server only.", ADMIN_REFUSED)
        rate_limit(services, f"oauth:authz:acct:{acct.id}", 20, 60)
        req = svc.unseal(request.form.get("request"), acct.id)
        if req is None:
            return _error(400, "This form has expired", "The sign-in request is too old or was changed. "
                          "Start the sign-in again from the extension.", "invalid_request")
        if request.form.get("decision") != "allow":
            return _redirect(redirect_url(req.redirect_uri, error="access_denied", state=req.state))
        code = svc.create_code(acct.id, req)
        return _redirect(redirect_url(req.redirect_uri, code=code, state=req.state))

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

    return bp


__all__ = ["make_oauth_blueprint"]
