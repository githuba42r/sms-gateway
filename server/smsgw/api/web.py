"""Browser UI: page shells (Jinja, no inline script/style) and response security headers.

All behaviour lives in static JS that calls the JSON API; nothing here duplicates business logic.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from flask import Blueprint, abort, g, jsonify, make_response, redirect, render_template, request

from ..mail import mask_email
from .admin import Services, resolve_principal

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
CSP_BASE = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:"
CSP = CSP_BASE + "; frame-ancestors 'none'"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,200}$")
_FIREBASE_SDK = ("firebase-auth.bundle.js",)
FIREBASE_CONNECT = ("https://identitytoolkit.googleapis.com https://securetoken.googleapis.com "
                    "https://www.googleapis.com")
# Pages/endpoints that stay reachable while the server has no administrator yet (everything else goes to /setup).
_SETUP_OPEN = ("/setup", "/healthz")
_SETUP_BLOCKED_POSTS = {"/api/v1/auth/login", "/api/v1/auth/login/firebase", "/api/v1/auth/login/totp",
                        "/api/v1/auth/login/totp/email-recovery", "/api/v1/auth/signup",
                        "/api/v1/auth/invite/accept", "/api/v1/auth/invite/claim", "/api/v1/auth/verify-email", "/api/v1/auth/totp/recover",
                        "/api/v1/auth/phone/start", "/api/v1/auth/password-reset/request",
                        "/api/v1/auth/password-reset/complete", "/api/v1/account/approve",
                        "/api/v1/account/approve/info"}


_NEXT = re.compile(r"^/[\x21-\x7e]{0,2047}$")


def safe_next(value) -> "str | None":
    """The login page's ``next``: a same-origin path (and query) only, else None. Refused: absolute and scheme-relative URLs
    (``//host``, ``/\\host``), backslashes, whitespace and control characters, anything over 2048 characters."""
    if not isinstance(value, str) or not _NEXT.match(value) or "\\" in value or value.startswith("//"):
        return None
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or not parts.path.startswith("/") or parts.path.startswith("//"):
        return None
    return value


def firebase_sdk_available() -> bool:
    d = WEB_DIR / "static" / "vendor" / "firebase"
    return all((d / f).is_file() for f in _FIREBASE_SDK)


def make_web_blueprint(services: Services, fcm=None, phoneauth=None) -> Blueprint:
    bp = Blueprint("web", __name__, template_folder=str(WEB_DIR / "templates"),
                   static_folder=str(WEB_DIR / "static"), static_url_path="/static")
    repos = services.repos

    setup_done = []          # sticky: an administrator, once present, cannot disappear (the last one is protected)

    def needs_setup() -> bool:
        if setup_done:
            return False
        if services.accounts.has_admin():
            setup_done.append(True)
            return False
        return True

    def firebase_login_ready() -> bool:
        """Google sign-in is offered (and the CSP relaxed) only when enabled AND configured AND the SDK is vendored."""
        return services.auth.firebase_ready() and firebase_sdk_available()

    @bp.record_once
    def _headers(state):
        @state.app.before_request
        def _setup_gate():
            # First-run: no administrator exists, so the only way forward is /setup (login must not be offered).
            p = request.path
            if p in _SETUP_OPEN or p.startswith("/static/") or not needs_setup():
                return None
            if p.startswith("/api/"):
                if request.method == "POST" and p in _SETUP_BLOCKED_POSTS:
                    return jsonify(error="setup_required"), 409
                return None
            if request.method == "GET":
                return redirect("/setup")
            return None

        @state.app.after_request
        def _secure(resp):
            csp = CSP
            if request.path == "/login" and resp.status_code == 200 and firebase_login_ready():
                cfg = services.auth.web_config() or {}
                csp = (CSP_BASE + f"; connect-src 'self' {FIREBASE_CONNECT}; "
                       f"frame-src https://{cfg.get('authDomain')} https://accounts.google.com; "
                       "frame-ancestors 'none'")
            resp.headers["Content-Security-Policy"] = csp
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["Referrer-Policy"] = "no-referrer"
            if not request.path.startswith("/static/"):
                # setdefault: the event stream sends "no-store, no-transform" (no proxy may compress or buffer it)
                resp.headers.setdefault("Cache-Control", "no-store")
            return resp

        state.app.jinja_env.autoescape = True

        @state.app.context_processor
        def _account_facts():
            # the header's "Your account" dialog (templates/_account_dialog.html); evaluated only for a signed-in page
            def facts(acct) -> dict:
                has_password, google = bool(acct.password_hash), acct.google_linked
                return {"has_password": has_password, "google": google,
                        "manage": has_password and services.twofactor.is_local(acct),
                        "methods": ", ".join(m for m, on in (("Password", has_password), ("Google", google)) if on) or "None",
                        "phone_possible": acct.role == "user" and phoneauth is not None}
            return {"account_facts": facts}

        @state.app.context_processor
        def _push_banner():
            # evaluated lazily by the template and only for admins: push (FCM) not configured yet
            return {"push_unconfigured": lambda: fcm is not None and fcm.get() is None}

    def _session_account():
        resolve_principal(services)
        return g.account if g.auth_via == "session" else None

    def _page(template: str, *, admin: bool = False, user_only: bool = False, **ctx):
        acct = _session_account()
        if acct is None:
            return redirect("/login")
        if admin and acct.role != "admin":
            abort(403, description="admin only")
        if user_only and acct.role == "admin":
            return redirect("/admin/users")      # admins manage the server only; there is nothing for them here
        return render_template(template, account=acct, is_admin=acct.role == "admin", **ctx)

    def _public_page(template: str, **ctx):
        return render_template(template, account=None, is_admin=False, **ctx)

    @bp.get("/login")
    def login_page():
        nxt = safe_next(request.args.get("next"))
        acct = _session_account()
        if acct is not None and request.args.get("link") == "google":
            # Account security, "Link a Google account": the Firebase popup runs on THIS page (the one page whose policy
            # admits Google sign-in), then the ID token is posted to /api/v1/account/google
            if not firebase_login_ready():
                return redirect("/account/security#google-accounts")
            return render_template("google_link.html", account=acct, is_admin=acct.role == "admin")
        if acct is not None:
            return redirect(nxt or "/")
        setup = needs_setup()
        google = (not setup) and firebase_login_ready()
        # an invitation claim (invite page, "Continue with Google") is shown only while it is valid AND Google
        # sign-in is offered; anything else is ignored and the cookie cleared
        cookie = services.claims.read(request)
        claimed = None
        if cookie and google:
            target = services.lifecycle.claim_account(services.claims.verify(cookie))
            claimed = mask_email(target.email) if target is not None else None
        phone = (not setup) and phoneauth is not None and phoneauth.enabled()
        required = services.auth.google_required()
        resp = make_response(_public_page("login.html", signup_enabled=services.auth.signup_enabled() and not required,
                                          needs_setup=setup, google=google, claimed_email=claimed, phone=phone,
                                          next_url=nxt, forgot=(not setup) and services.mail.configured(),
                                          google_required=required))
        if cookie and claimed is None:
            services.claims.clear(resp)
        return resp

    @bp.get("/admin/login")
    def admin_login_page():
        """Local username/password sign-in only (+ the TOTP step), whatever the Google settings: the administrators' way in
        while Google sign-in is required. Same login API, so every account is under the normal rules here."""
        nxt = safe_next(request.args.get("next"))
        acct = _session_account()
        if acct is not None:
            return redirect(nxt or ("/admin/users" if acct.role == "admin" else "/"))
        return _public_page("login.html", admin_login=True, signup_enabled=False, needs_setup=needs_setup(), google=False,
                            claimed_email=None, phone=False, next_url=nxt, google_required=False)

    @bp.get("/setup")
    def setup_page():
        if services.accounts.has_admin():
            abort(404)
        return _public_page("setup.html")

    @bp.get("/signup")
    def signup_page():
        if not services.auth.signup_enabled():
            abort(404)
        if _session_account() is not None:
            return redirect("/")
        if services.auth.google_required():
            return redirect("/login")                # no local signup: sign up with Google on the login page
        return _public_page("signup.html", requires_approval=services.auth.requires_approval(),
                            verifies_email=services.mail.configured())

    # Link pages (invitation, email verification, TOTP recovery, password reset). A GET has NO side effects and never
    # looks the token up, so a mail scanner that prefetches the link cannot consume it: the token only travels in a data
    # attribute and is POSTed to the API when the person presses the button. (Referrer-Policy: no-referrer applies to
    # every page.)
    def _link_page(template: str, token: str, **ctx):
        if not _TOKEN_RE.match(token):
            abort(404)
        return _public_page(template, token=token, **ctx)

    @bp.get("/invite/<token>")
    def invite_page(token):
        google = firebase_login_ready()
        return _link_page("invite.html", token, google=google, google_only=google and services.auth.google_required())

    @bp.get("/totp/recover/<token>")
    def totp_recover_page(token):
        return _link_page("totp_recover.html", token)

    @bp.get("/verify-email/<token>")
    def verify_email_page(token):
        return _link_page("verify_email.html", token)

    @bp.get("/password-reset/<token>")
    def password_reset_page(token):
        return _link_page("password_reset.html", token)

    @bp.get("/approve/<token>")
    def approve_page(token):
        return _link_page("approve.html", token)

    @bp.get("/")
    def home():
        return _page("home.html", user_only=True)

    @bp.get("/conversations")
    def conversations():
        return _page("conversations.html", user_only=True)

    @bp.get("/conversation/<path:number>")
    def conversation(number):
        # Task 54: the same two-pane page with this thread preselected (old links and the address bar keep working)
        return _page("conversations.html", number=number, user_only=True)

    @bp.get("/contacts")
    def contacts_page():
        return _page("contacts.html", user_only=True)

    @bp.get("/devices")
    def devices():
        return _page("devices.html", user_only=True)

    @bp.get("/devices/pair")
    def pair():
        return _page("pair.html", user_only=True)

    @bp.get("/pair")
    def pair_landing():
        """Public landing page of the pairing QR (``https://<host>/pair#code=<CODE>``, Task 48), for a phone that opened
        the QR with its camera instead of the app. Static: the code is in the URL fragment, which the browser never
        sends, so the server cannot see (or log) it; pairlanding.js only shows it next to the server address."""
        # Task 50: the host only (host[:port]), exactly what the app's "Server host" field takes
        host = urlsplit(services.settings.public_url.strip()).netloc.lower()
        resp = make_response(_public_page("pair_landing.html", server_host=host))
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @bp.get("/webhooks")
    def webhooks():
        return _page("webhooks.html", user_only=True)

    @bp.get("/tokens")
    def tokens():
        return _page("tokens.html", user_only=True)

    @bp.get("/account/security")
    def account_security():
        acct = _session_account()
        if acct is None:
            return redirect("/login")
        return render_template("security.html", account=acct, is_admin=acct.role == "admin",
                               fragment=request.args.get("fragment") == "1",     # the page's content only, for the settings modal
                               applicable=services.twofactor.is_local(acct),
                               phone_card=acct.role == "user" and services.twofactor.is_local(acct),
                               has_password=bool(acct.password_hash), google_count=acct.google_link_count,
                               # a change then waits for an emailed link and needs no password / code (the page says so up front);
                               # without a verified address and outgoing mail the forms keep asking for the current password
                               by_email=acct.status == "active" and services.lifecycle.can_confirm_by_email(acct))

    def _admin_redirect(target: str):
        acct = _session_account()
        if acct is None:
            return redirect("/login")
        if acct.role != "admin":
            abort(403, description="admin only")
        return redirect(target)

    @bp.get("/admin")
    def admin_home():
        return _admin_redirect("/admin/users")      # the dashboard strip lives at the top of the Users page

    @bp.get("/admin/firebase-guide")
    def admin_firebase_guide():
        return _page("firebase_guide.html", admin=True)

    @bp.get("/admin/accounts")
    def admin_accounts():
        return _admin_redirect("/admin/users")      # accounts and users are one list now (old links keep working)

    @bp.get("/admin/users")
    def admin_users():
        return _page("admin_users.html", admin=True)

    @bp.get("/admin/users/<account_id>")
    def admin_user_detail(account_id):
        acct = _session_account()
        if acct is not None and acct.role == "admin" and not re.match(r"^[0-9a-f]{32}$", account_id):
            abort(404)
        return _page("admin_user_detail.html", admin=True, account_id=account_id)

    @bp.get("/admin/settings")
    def admin_settings():
        return _page("admin_settings.html", admin=True, section="overview")

    @bp.get("/admin/email")
    def admin_email():
        return _page("admin_email.html", admin=True, section="email")

    @bp.get("/admin/fcm")
    def admin_fcm():
        return _page("admin_fcm.html", admin=True, section="fcm")

    @bp.get("/admin/auth")
    def admin_auth():
        from urllib.parse import urlparse
        from ..web import csp_docs, proxy_docs      # documentation strings only; they never influence the headers sent
        host = urlparse(services.settings.public_url).hostname or ""
        saved = (services.auth.web_config() or {}).get("authDomain")
        domain = saved if isinstance(saved, str) and re.match(r"^[A-Za-z0-9.-]{1,253}$", saved) else None
        return _page("admin_auth.html", admin=True, section="auth", sdk_vendored=firebase_sdk_available(),
                     server_host=host if re.match(r"^[A-Za-z0-9.:\[\]-]{1,253}$", host) else "",
                     csp_strict=csp_docs.strict_policy(), csp_google=csp_docs.login_policy_with_google(domain),
                     csp_override=csp_docs.override_policy(domain),
                     nginx_full=proxy_docs.nginx_full(domain), caddy_full=proxy_docs.caddy_full(domain))

    @bp.get("/admin/audit")
    def admin_audit():
        return _page("admin_audit.html", admin=True, section="audit")

    return bp
