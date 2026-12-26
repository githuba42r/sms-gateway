"""Session-only Google account links of the signed-in account (docs/superpowers/specs/2026-12-26-google-account-linking-design.md
§3.3): list, link (a Google ID token from the same Firebase popup as the login page) and de-link. Any account, including
Google-only ones and administrators. CSRF like every other session API."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from ..googlelinks import MAX_LINKS
from ..notify import SecurityNotifier
from ..ratelimit import rate_limit
from .admin import Services, abort_json, enforce_csrf, resolve_principal


def make_google_links_blueprint(services: Services) -> Blueprint:
    bp = Blueprint("v1_google", __name__)
    links = services.links
    notify = SecurityNotifier(services.mail, services.settings)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()
        if g.auth_via != "session":
            abort_json(401, "authentication required")
        rate_limit(services, f"google:acct:{g.account.id}", 30, 60)

    @bp.get("/api/v1/account/google")
    def google_list():
        return jsonify(links=links.list(g.account.id), limit=MAX_LINKS,
                       enabled=services.auth.firebase_ready(), required=services.auth.google_required())

    @bp.post("/api/v1/account/google")
    def google_link():
        if not services.auth.firebase_ready():
            return jsonify(error="google_disabled"), 404
        body = request.get_json(silent=True)
        got = services.firebase.verify(body if isinstance(body, dict) else {})
        if got is None:
            return jsonify(error="invalid_id_token"), 400
        uid, claims = got
        email = services.firebase.verified_email(claims)
        if email is None:
            return jsonify(error="google_email_unverified"), 403
        res, link = links.link(g.account, uid, email)
        if res in ("taken", "limit"):
            # taken: linked to this or ANOTHER account; one code, which account is never disclosed
            code = "google_already_linked" if res == "taken" else "google_link_limit"
            return jsonify(error=code, **({"limit": MAX_LINKS} if res == "limit" else {})), 409
        if link is None:
            return jsonify(error="not_found"), 404
        services.audit.record(g.account.id, "google.linked", "user", g.account.id, "via=profile")
        notify("google_linked", services.repos.accounts.get(g.account.id))
        return jsonify(links.view(link)), 201

    @bp.delete("/api/v1/account/google/<link_id>")
    def google_unlink(link_id):
        res = links.unlink(g.account, link_id, google_required=services.auth.google_required())
        if res == "not_found":
            return jsonify(error="not_found"), 404
        if res == "last_method":
            return jsonify(error="last_sign_in_method",
                           detail="this is the last way to sign in to the account: link another Google account first"), 409
        services.audit.record(g.account.id, "google.unlinked", "user", g.account.id)
        notify("google_unlinked", services.repos.accounts.get(g.account.id))
        return jsonify(ok=True)

    return bp
