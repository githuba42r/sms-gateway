"""Browser UI: page shells (Jinja, no inline script/style) and response security headers.

All behaviour lives in static JS that calls the JSON API; nothing here duplicates business logic.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from flask import Blueprint, abort, g, redirect, render_template, request

from .admin import Services, resolve_principal

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "frame-ancestors 'none'")
FIREBASE_WEB_CONFIG_KEY = "firebase_web_config"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,200}$")
_FIREBASE_SDK = ("firebase-app-compat.js", "firebase-auth-compat.js")


def firebase_sdk_available() -> bool:
    d = WEB_DIR / "static" / "vendor" / "firebase"
    return all((d / f).is_file() for f in _FIREBASE_SDK)


def make_web_blueprint(services: Services, fcm=None) -> Blueprint:
    bp = Blueprint("web", __name__, template_folder=str(WEB_DIR / "templates"),
                   static_folder=str(WEB_DIR / "static"), static_url_path="/static")
    repos = services.repos

    @bp.record_once
    def _headers(state):
        @state.app.after_request
        def _secure(resp):
            resp.headers["Content-Security-Policy"] = CSP
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["Referrer-Policy"] = "no-referrer"
            if not request.path.startswith("/static/"):
                resp.headers["Cache-Control"] = "no-store"
            return resp

        state.app.jinja_env.autoescape = True

        @state.app.context_processor
        def _push_banner():
            # evaluated lazily by the template and only for admins: push (FCM) not configured yet
            return {"push_unconfigured": lambda: fcm is not None and fcm.get() is None}

    def _session_account():
        resolve_principal(services)
        return g.account if g.auth_via == "session" else None

    def _page(template: str, *, admin: bool = False, **ctx):
        acct = _session_account()
        if acct is None:
            return redirect("/login")
        if admin and acct.role != "admin":
            abort(403, description="admin only")
        return render_template(template, account=acct, is_admin=acct.role == "admin", **ctx)

    def _public_page(template: str, **ctx):
        return render_template(template, account=None, is_admin=False, **ctx)

    def _firebase_config() -> Optional[dict]:
        if services.settings.identity_provider != "firebase" or not firebase_sdk_available():
            return None
        try:
            cfg = json.loads(repos.settings.get(FIREBASE_WEB_CONFIG_KEY) or "")
        except ValueError:
            return None
        return cfg if isinstance(cfg, dict) and cfg.get("apiKey") and cfg.get("projectId") else None

    @bp.get("/login")
    def login_page():
        if _session_account() is not None:
            return redirect("/")
        cfg = _firebase_config()
        return _public_page("login.html", signup_enabled=services.settings.signup_enabled,
                            needs_setup=not services.accounts.has_admin(),
                            firebase_config=json.dumps(cfg, separators=(",", ":")) if cfg else None)

    @bp.get("/setup")
    def setup_page():
        if services.accounts.has_admin():
            abort(404)
        return _public_page("setup.html")

    @bp.get("/signup")
    def signup_page():
        if not services.settings.signup_enabled:
            abort(404)
        if _session_account() is not None:
            return redirect("/")
        return _public_page("signup.html", requires_approval=services.settings.signup_requires_approval,
                            verifies_email=services.mail.configured())

    # Link pages (invitation, email verification). A GET has NO side effects and never looks the token up, so a
    # mail scanner that prefetches the link cannot consume it: the token only travels in a data attribute and is
    # POSTed to the API when the person presses the button. (Referrer-Policy: no-referrer applies to every page.)
    def _link_page(template: str, token: str, **ctx):
        if not _TOKEN_RE.match(token):
            abort(404)
        return _public_page(template, token=token, **ctx)

    @bp.get("/invite/<token>")
    def invite_page(token):
        cfg = _firebase_config()
        return _link_page("invite.html", token, firebase_config=json.dumps(cfg, separators=(",", ":")) if cfg else None)

    @bp.get("/totp/recover/<token>")
    def totp_recover_page(token):
        return _link_page("totp_recover.html", token)

    @bp.get("/verify-email/<token>")
    def verify_email_page(token):
        return _link_page("verify_email.html", token)

    @bp.get("/")
    def home():
        return _page("home.html")

    @bp.get("/conversation/<path:number>")
    def conversation(number):
        return _page("conversation.html", number=number)

    @bp.get("/devices")
    def devices():
        return _page("devices.html")

    @bp.get("/devices/pair")
    def pair():
        return _page("pair.html")

    @bp.get("/webhooks")
    def webhooks():
        return _page("webhooks.html")

    @bp.get("/tokens")
    def tokens():
        return _page("tokens.html")

    @bp.get("/account/security")
    def account_security():
        acct = _session_account()
        if acct is None:
            return redirect("/login")
        return render_template("security.html", account=acct, is_admin=acct.role == "admin",
                               applicable=services.twofactor.is_local(acct))

    @bp.get("/admin/firebase-guide")
    def admin_firebase_guide():
        return _page("firebase_guide.html", admin=True)

    @bp.get("/admin/accounts")
    def admin_accounts():
        return _page("admin_accounts.html", admin=True)

    @bp.get("/admin/users")
    def admin_users():
        return _page("admin_users.html", admin=True)

    @bp.get("/admin/email")
    def admin_email():
        return _page("admin_email.html", admin=True)

    @bp.get("/admin/fcm")
    def admin_fcm():
        return _page("admin_fcm.html", admin=True)

    return bp
