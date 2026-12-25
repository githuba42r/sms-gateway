"""First-run setup, auth (session + API token) and account administration endpoints."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from datetime import timedelta

from flask import Blueprint, abort, g, jsonify, make_response, request, session

from ..adminops import AdminError, UserActions
from ..audit import AuditLog
from ..authconfig import AuthConfig
from ..config import Settings
from ..db.repos import Account, Conflict, Repos
from ..identity import (PBKDF2_ITERATIONS, AccountService, FirebaseIdentity, LocalIdentity,
                        SetupRequired)
from ..invites import AccountLifecycle
from ..inviteclaim import InviteClaims
from ..crypto.envelope import EnvelopeCrypto
from ..deviceauth import DeviceAuth
from ..pairing import PairingService
from ..ratelimit import InProcessRateLimiter, RateLimiter, client_key, rate_limit
from ..tokens import TokenService
from ..mail import MailService, Mailer, normalise_email
from ..notify import SecurityNotifier
from ..twofactor import TwoFactorService
from .. import totp as _totp

_SAFE = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Services:
    repos: Repos
    settings: Settings
    master_key: bytes
    accounts: AccountService
    local: LocalIdentity
    firebase: Optional[FirebaseIdentity]
    tokens: TokenService
    now: Callable[[], float]
    crypto: EnvelopeCrypto = None  # type: ignore[assignment]
    device_auth: DeviceAuth = None  # type: ignore[assignment]
    pairing: Optional[PairingService] = None
    limiter: RateLimiter = None  # type: ignore[assignment]
    twofactor: TwoFactorService = None  # type: ignore[assignment]
    mail: MailService = None  # type: ignore[assignment]
    lifecycle: AccountLifecycle = None  # type: ignore[assignment]
    auth: AuthConfig = None  # type: ignore[assignment]
    audit: AuditLog = None  # type: ignore[assignment]
    useradmin: UserActions = None  # type: ignore[assignment]
    claims: InviteClaims = None  # type: ignore[assignment]
    conflicts: Any = None          # NumberConflictService (Task 74b), attached by create_app

    @classmethod
    def build(cls, repos: Repos, settings: Settings, *, master_key: bytes,
              now: Callable[[], float] = time.time, firebase_project_id: Optional[str] = None,
              firebase_verifier: Optional[Callable] = None, server_key=None, mailer: Optional[Mailer] = None, limiter: Optional[RateLimiter] = None,
              pbkdf2_iterations: int = PBKDF2_ITERATIONS) -> "Services":
        crypto = EnvelopeCrypto(master_key)
        mail = MailService(repos.settings, repos.outbox, crypto, settings, now, mailer=mailer)
        notifier = SecurityNotifier(mail, settings)
        auth = AuthConfig(repos.settings, settings, firebase_project_id)
        kw = {"verifier": firebase_verifier} if firebase_verifier else {}
        fb = FirebaseIdentity(auth.project_id, repos.accounts, signup_enabled=auth.signup_enabled,
                              requires_approval=auth.requires_approval,
                              account_tokens=repos.account_tokens, on_event=notifier, now=now, **kw)
        accounts = AccountService(repos.accounts, repos.settings, now,
                                  requires_approval=auth.requires_approval,
                                  iterations=pbkdf2_iterations)
        lifecycle = AccountLifecycle(repos, accounts, mail, settings.public_url, now, on_event=notifier,
                                     iterations=pbkdf2_iterations,
                                     requires_approval=auth.requires_approval)
        pairing = (PairingService(repos, crypto, master_key, settings.public_url,
                                  server_key.public_pem(), now) if server_key else None)
        if pairing is not None:
            pairing.region = settings.default_region
        return cls(repos, settings, master_key,
                   accounts,
                   LocalIdentity(repos.accounts, now, pbkdf2_iterations), fb, TokenService(repos.tokens, repos.devices, now), now,
                   crypto, DeviceAuth(repos.devices, repos.accounts), pairing,
                   limiter or InProcessRateLimiter(clock=now),
                   TwoFactorService(repos.accounts, crypto, master_key, now,
                                    recovery_iterations=min(_totp.RECOVERY_ITERATIONS, pbkdf2_iterations),
                                    on_event=notifier),
                   mail, lifecycle, auth, AuditLog(repos.audit, now),
                   UserActions(repos, mail, AuditLog(repos.audit, now)),
                   InviteClaims(master_key, now, secure=settings.public_url.lower().startswith("https://")))


def start_session(acct: Account) -> str:
    """Replaces the cookie session with a fresh one for ``acct``; returns its CSRF token."""
    session.clear()
    session["account_id"] = acct.id
    session["epoch"] = acct.session_epoch
    session["csrf"] = secrets.token_urlsafe(32)
    session.permanent = True
    return session["csrf"]


def revoke_sessions(services: "Services", account_id: str, *, keep_current: bool = True) -> int:
    """Task 71 (L3): signs out every cookie session of the account (all browsers) by bumping its session epoch. With
    ``keep_current`` the calling browser's own session moves to the new epoch (same CSRF token), so only the OTHER
    sessions end. Returns the new epoch."""
    epoch = services.repos.accounts.bump_session_epoch(account_id)
    if keep_current and session.get("account_id") == account_id:
        session["epoch"] = epoch
    return epoch


def derive_session_key(master_key: bytes) -> bytes:
    return hmac.new(master_key, b"smsgw|flask-session", hashlib.sha256).digest()


def _bearer() -> Optional[str]:
    h = request.headers.get("Authorization", "")
    return h[7:].strip() if h[:7].lower() == "bearer " else None


def resolve_principal(services: Services) -> None:
    """Sets g.account / g.api_token / g.auth_via ('token' | 'session' | None).

    Reusable by other blueprints (Task 12) together with `enforce_csrf`.
    """
    g.account, g.api_token, g.auth_via = None, None, None
    raw = _bearer()
    if raw is not None:
        tok = services.tokens.verify_token(raw)
        acct = services.repos.accounts.get(tok.account_id) if tok else None
        if tok and acct and acct.status == "active":
            g.account, g.api_token, g.auth_via = acct, tok, "token"
        return
    aid = session.get("account_id")
    if aid:
        acct = services.repos.accounts.get(aid)
        # a cookie issued before the account's sessions were revoked (sign out others, password or 2FA change) is dead;
        # cookies from before migration 0017 carry no epoch and count as 0
        if acct and acct.status == "active" and session.get("epoch", 0) == acct.session_epoch:
            g.account, g.auth_via = acct, "session"


def enforce_csrf() -> None:
    """Cookie-session state changes need X-CSRF-Token; bearer-token requests are exempt."""
    if request.method in _SAFE or g.get("auth_via") != "session":
        return
    sent, want = request.headers.get("X-CSRF-Token", ""), session.get("csrf", "")
    if not want or not hmac.compare_digest(sent, want):
        abort(403, description="invalid CSRF token")


def _body() -> dict[str, Any]:
    """JSON object bodies only (Task 71, L2 login CSRF): a cross-site HTML form can only send form-encoded,
    multipart or text/plain bodies, never ``Content-Type: application/json`` without a CORS preflight this server
    never grants. So a form POST to /setup, login (password, Google, TOTP) or signup reads as an empty body and can
    never sign the victim's browser into an attacker's account. Every first-party client (web app, extension) sends
    JSON."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def forbid_admin() -> None:
    """User-only features: an administrator (session OR a token that predates the role split) gets 403."""
    if g.get("account") is not None and g.account.role == "admin":
        abort_json(403, "admin_cannot_use_user_features")


def require_admin_session() -> Account:
    if g.auth_via != "session":
        abort_json(401, "authentication required")
    if g.account.role != "admin":
        abort_json(403, "admin only")
    return g.account


def _public(a: Account) -> dict:
    return {"id": a.id, "username": a.username, "role": a.role, "status": a.status,
            "created_ts": a.created_ts}


def _json_error(e):
    return jsonify(error=getattr(e, "description", str(e))), e.code


def abort_json(code: int, msg: str, **extra):
    abort(make_response(jsonify(error=msg, **extra), code))


MAX_REQUEST_BYTES = 1024 * 1024


def make_admin_blueprint(services: Services) -> Blueprint:
    bp = Blueprint("admin", __name__)

    @bp.record_once
    def _configure(state):
        app = state.app
        app.secret_key = derive_session_key(services.master_key)
        app.config.update(
            PERMANENT_SESSION_LIFETIME=timedelta(days=7), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
            SESSION_COOKIE_SECURE=services.settings.public_url.lower().startswith("https://"),
            # Task 39: no request body above 1 MiB is read into memory (413); the device message upload raises its
            # own cap (MAX_UPLOAD_BYTES), the contacts upload keeps 1 MiB
            MAX_CONTENT_LENGTH=MAX_REQUEST_BYTES)

    for _code in (400, 401, 403, 404, 405, 413):
        bp.app_errorhandler(_code)(_json_error)

    @bp.before_request
    def _auth():
        resolve_principal(services)
        enforce_csrf()

    _login = start_session

    _require_admin = require_admin_session

    # ---- first run ----
    @bp.post("/setup")
    def setup():
        if services.accounts.has_admin():
            abort(404)
        b = _body()
        try:
            acct = services.accounts.create_first_admin(b.get("username"), b.get("password"))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Conflict:
            return jsonify(error="username taken"), 409
        if acct is None:
            abort(404)
        return jsonify(_public(acct)), 201

    # ---- auth ----
    def _setup_required():
        """No administrator yet: /setup is the only way in. Login (any kind) must not run, and a Google login
        must never become the first account (that would lock /setup out)."""
        return None if services.accounts.has_admin() else (jsonify(error="setup_required"), 409)

    @bp.post("/api/v1/auth/login")
    def login():
        rate_limit(services, f"login:ip:{client_key()}", 20, 60)
        if (blocked := _setup_required()) is not None:
            return blocked
        b = _body()
        if "id_token" in b:
            return _firebase_login(b)
        acct = services.local.authenticate(b)
        if acct is None:
            return jsonify(error="invalid credentials"), 401
        if acct.totp_enabled:
            # half-login: password was right, no session yet. TASK 21: email recovery hangs off this challenge.
            return jsonify(totp_required=True, challenge=services.twofactor.issue_challenge(acct),
                           email_recovery=services.mail.configured())
        return jsonify(account=_public(acct), csrf_token=_login(acct))

    def _firebase_login(b):
        """Google (Firebase) sign-in: the ID token is verified server-side against the CURRENT project id.
        An invitation claim cookie (invite page, "Continue with Google") authorises linking the invited account
        to ANY verified Google account; it is single use and cleared on every terminal outcome."""
        if not services.auth.firebase_enabled():
            return jsonify(error="invalid credentials"), 401
        cookie = services.claims.read(request)
        claim = services.claims.verify(cookie) if cookie else None
        res = services.firebase.check_ex(b, claim)
        if res.reason == "pending_approval":
            resp = make_response(jsonify(error="pending_approval"), 403)
        elif res.reason == "signup_disabled":
            resp = make_response(jsonify(error="signup_disabled",
                                         **({"google_email": res.google_email} if res.google_email else {})), 403)
        elif res.reason in ("google_email_unverified", "invitation_expired"):
            resp = make_response(jsonify(error=res.reason), 403)
        elif res.account is None:
            resp = make_response(jsonify(error="invalid credentials"), 401)
        else:
            if res.via == "google_claim":
                services.audit.record(res.account.id, "user.invite.accept", "user", res.account.id,
                                      f"via=google_claim google={res.google_email or '-'}")
            resp = make_response(jsonify(account=_public(res.account), csrf_token=_login(res.account)))
        # a bad/expired/forged cookie is cleared too; a rejected ID token (reason invalid) leaves a good claim alone
        if cookie and (res.claim_spent or claim is None):
            services.claims.clear(resp)
        return resp

    @bp.post("/api/v1/auth/login/firebase")
    def login_firebase():
        rate_limit(services, f"login:ip:{client_key()}", 20, 60)
        if (blocked := _setup_required()) is not None:
            return blocked
        return _firebase_login(_body())

    @bp.get("/api/v1/auth/firebase-config")
    def firebase_config():
        """Public: only the web config Firebase itself publishes in every web page (never a secret)."""
        return jsonify(services.auth.public_config())

    @bp.post("/api/v1/auth/login/totp")
    def login_totp():
        rate_limit(services, f"login:ip:{client_key()}", 20, 60)    # same budget as the password step
        if (blocked := _setup_required()) is not None:
            return blocked
        b = _body()
        acct, reason = services.twofactor.resolve_challenge(b.get("challenge"))
        if acct is None:
            return jsonify(error=reason), 401
        res = services.twofactor.check(acct.id, code=b.get("code"), recovery_code=b.get("recovery_code"))
        if not res.ok:
            return jsonify(error="invalid credentials"), 401
        services.twofactor.clear_failures(acct.id)
        out = dict(account=_public(acct), csrf_token=_login(acct))
        if res.via == "recovery":
            out["recovery_codes_remaining"] = res.remaining
        return jsonify(out)

    @bp.post("/api/v1/auth/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @bp.get("/api/v1/auth/csrf")
    def csrf():
        if g.auth_via != "session":
            return jsonify(error="authentication required"), 401
        return jsonify(csrf_token=session["csrf"])

    @bp.post("/api/v1/auth/signup")
    def signup():
        rate_limit(services, f"signup:ip:{client_key()}", 5, 3600)
        if not services.auth.signup_enabled():
            return jsonify(error="signup disabled"), 403
        b = _body()
        try:
            normalise_email(b.get("email"))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        try:
            status = services.lifecycle.signup(b.get("username"), b.get("password"), b.get("email"))
        except SetupRequired:
            return jsonify(error="setup_required"), 409
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Conflict:
            return jsonify(error="username taken"), 409
        # the answer is identical whether the email was new or already in use (no account enumeration)
        return jsonify(status=status, message="Account request received."), 201

    # ---- admin ----
    @bp.get("/api/v1/admin/accounts")
    def list_accounts():
        _require_admin()
        status = request.args.get("status")
        accts = (services.repos.accounts.list_pending() if status == "pending"
                 else services.repos.accounts.list_all())
        if status and status != "pending":
            accts = [a for a in accts if a.status == status]
        return jsonify(accounts=[_public(a) for a in accts])

    # legacy routes (kept at these paths): approve/reject share the guards of the console's block/delete
    # (not yourself, never the last active administrator, audit incl. denied attempts, one transaction)
    def _user_action(name, fn):
        _require_admin()
        try:
            fn()
        except AdminError as e:
            if e.code != "not_found":
                services.audit.record(g.account.id, f"user.{name}.denied", "user", account_id_of(), f"reason={e.code}")
            return jsonify(error=e.code, **({"detail": e.detail} if e.detail else {})), e.status
        return jsonify(ok=True)

    def account_id_of():
        return request.view_args["account_id"]

    @bp.post("/api/v1/admin/accounts/<account_id>/approve")
    def approve(account_id):
        return _user_action("approve", lambda: services.useradmin.approve_user(g.account, account_id))

    @bp.post("/api/v1/admin/accounts/<account_id>/reject")
    def reject(account_id):
        return _user_action("reject", lambda: services.useradmin.reject_user(g.account, account_id))

    return bp
