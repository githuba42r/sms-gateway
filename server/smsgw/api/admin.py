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
from ..googlelinks import GoogleLinks
from ..deviceauth import DeviceAuth
from ..keyproof import KeyProof, request_paths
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
    key_proof: KeyProof = None  # type: ignore[assignment]   # extension OAuth: proofs of key-bound tokens
    links: GoogleLinks = None  # type: ignore[assignment]      # linked Google accounts (google-account-linking spec)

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
        links = GoogleLinks(repos, crypto, now)
        fb = FirebaseIdentity(auth.project_id, repos.accounts, signup_enabled=auth.signup_enabled,
                              requires_approval=auth.requires_approval,
                              account_tokens=repos.account_tokens, on_event=notifier, now=now, links=links, **kw)
        accounts = AccountService(repos.accounts, repos.settings, now,
                                  requires_approval=auth.requires_approval,
                                  iterations=pbkdf2_iterations)
        lifecycle = AccountLifecycle(repos, accounts, mail, settings.public_url, now, on_event=notifier,
                                     iterations=pbkdf2_iterations,
                                     requires_approval=auth.requires_approval)
        key_proof = KeyProof()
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
                   InviteClaims(master_key, now, secure=settings.public_url.lower().startswith("https://")),
                   key_proof=key_proof, links=links)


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


# Extension tokens (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §6.3): deny by default. Exactly these
# (method, url rule) pairs are reachable with a token of kind ``extension``; everything else is 403
# extension_token_route_not_allowed. tests/oauth/test_extension_allowlist.py walks every registered route against this set.
EXTENSION_ROUTES = frozenset({
    ("POST", "/api/v1/messages"),               # send an SMS, or an MMS of text + staged attachments (no subject)
    ("POST", "/api/v1/attachments"),            # stage one picture for an MMS (raw body; no ?thumb_of=)
    ("GET", "/api/v1/messages"),
    ("GET", "/api/v1/messages/<job_id>"),
    ("GET", "/api/v1/conversations"),
    ("GET", "/api/v1/contacts"),                # read-only: names for numbers, recipient suggestions
    ("GET", "/api/v1/devices"),                 # the Send tab's device / SIM choice
    ("DELETE", "/api/v1/tokens/current"),       # sign out
    ("GET", "/api/v1/events"),                  # §8.2: live contacts.synced / contacts.changed ONLY (v1_events filters)
})
EXTENSION_ORIGINS = ("chrome-extension://", "moz-extension://")


def is_extension_token(tok) -> bool:
    """A token under the extension rules (§6.3): kind ``extension``, or any key-bound token (only OAuth mints those)."""
    return tok is not None and (tok.kind == "extension" or bool(tok.bound_key))


def _bearer_token(services: Services, raw: str):
    """The verified token for this request's bearer (looked up once per request)."""
    cached = g.get("_bearer_tok")
    if cached is not None and cached[0] == raw:
        return cached[1]
    tok = services.tokens.verify_token(raw)
    g._bearer_tok = (raw, tok)
    return tok


def admit_token(services: Services, tok) -> None:
    """The single place where a verified token's extra rules apply, before any route runs (aborts on refusal):
    an extension token without a key never authenticates (401); a key-bound token needs a fresh, unreplayed proof (401 key_proof_required | key_proof_invalid | key_proof_skew, §3.4); an
    extension token is refused from a web page origin (403 extension_token_origin, §6.4) and outside EXTENSION_ROUTES
    (403 extension_token_route_not_allowed, §6.3). Idempotent within a request (the proof is checked once)."""
    if g.get("_tok_admitted") == tok.id:
        return
    if tok.kind == "extension" and not tok.bound_key:
        abort_json(401, "authentication required")        # every extension token is key-bound; nothing else authenticates
    if tok.bound_key:
        _raise_upload_cap(services)
        err = services.key_proof.check(tok.bound_key, request.headers, request.method, request_paths(request),
                                       request.get_data(), services.now(), tok.id)
        if err is not None:
            abort_json(401, err)
    if is_extension_token(tok):
        origin = request.headers.get("Origin")
        if origin is not None and not origin.startswith(EXTENSION_ORIGINS):
            abort_json(403, "extension_token_origin")
        method = "GET" if request.method == "HEAD" else request.method
        rule = request.url_rule.rule if request.url_rule is not None else None
        if (method, rule) not in EXTENSION_ROUTES:
            abort_json(403, "extension_token_route_not_allowed")
        if rule == "/api/v1/messages" and method == "POST":
            b = request.get_json(silent=True)
            if isinstance(b, dict) and b.get("subject"):              # text + attachments only
                abort_json(403, "extension_token_route_not_allowed")
        if rule == UPLOAD_ROUTE and "thumb_of" in request.args:       # one picture per upload, no browser-made thumbnails
            abort_json(403, "extension_token_route_not_allowed")
    g._tok_admitted = tok.id


UPLOAD_ROUTE = "/api/v1/attachments"


def _raise_upload_cap(services: Services) -> None:
    """The key proof hashes the raw body, so a key-bound token's upload is read here, before the MMS blueprint's own body cap
    runs: apply that cap (MMS_MAX_ATTACHMENT_BYTES instead of the app-wide 1 MiB) the same way, from Content-Length before a
    byte is read and while a chunked body streams, answering the same 413 payload_too_large."""
    if request.method != "POST" or request.path != UPLOAD_ROUTE:
        return
    cap = services.settings.mms_max_attachment_bytes
    if request.content_length is not None and request.content_length > cap:
        abort_json(413, "payload_too_large", detail=f"max {cap} bytes")
    request.max_content_length = cap + 1
    if request.content_length is None and len(request.get_data()) > cap:
        abort_json(413, "payload_too_large", detail=f"max {cap} bytes")


def token_gate(services: Services) -> None:
    """App-wide ``before_request``: any request carrying a valid API token passes ``admit_token`` first, whatever the route
    (also routes that never read the token), so an extension token is denied everywhere outside its allow-list."""
    raw = _bearer()
    if raw is None:
        return
    tok = _bearer_token(services, raw)
    if tok is not None:
        admit_token(services, tok)


def resolve_principal(services: Services) -> None:
    """Sets g.account / g.api_token / g.auth_via ('token' | 'session' | None).

    Reusable by other blueprints (Task 12) together with `enforce_csrf`.
    """
    g.account, g.api_token, g.auth_via = None, None, None
    raw = _bearer()
    if raw is not None:
        tok = _bearer_token(services, raw)
        if tok is not None:
            admit_token(services, tok)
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


def google_only(services: "Services", acct: Account) -> bool:
    """Google sign-in required (spec §3.4) and ``acct`` is a non-administrator WITH a Google link: no local password sign-in
    for it. Accounts without a link keep local sign-in until they link one (grandfathered, §3.5)."""
    return acct.role != "admin" and acct.google_linked and services.auth.google_required()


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

    @bp.before_app_request
    def _token_gate():
        token_gate(services)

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
        if google_only(services, acct):
            # only after the CORRECT password (wrong/unknown credentials answered the generic error above: no oracle)
            return jsonify(error="google_required", detail="this server requires Google sign-in for your account"), 403
        if acct.totp_enabled:
            # half-login: password was right, no session yet. TASK 21: email recovery hangs off this challenge.
            return jsonify(totp_required=True, challenge=services.twofactor.issue_challenge(acct),
                           email_recovery=services.mail.configured())
        return jsonify(account=_public(acct), csrf_token=_login(acct), **_nudge(acct))

    def _nudge(acct: Account) -> dict:
        """A local sign-in of an account without a Google link while Google sign-in is offered: the web app suggests linking
        one (static/googlenudge.js)."""
        from .web import firebase_sdk_available
        return {"link_google": True} if (not acct.google_linked and services.auth.firebase_ready()
                                         and firebase_sdk_available()) else {}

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
        elif res.reason == "google_already_linked":
            resp = make_response(jsonify(error=res.reason), 409)
        elif res.account is None:
            resp = make_response(jsonify(error="invalid credentials"), 401)
        else:
            if res.via == "google_claim":
                services.audit.record(res.account.id, "user.invite.accept", "user", res.account.id,
                                      f"via=google_claim google={res.google_email or '-'}")
            resp = make_response(jsonify(account=_public(res.account), csrf_token=_login(res.account)))
        if res.linked and res.account is not None:          # never the Google email
            services.audit.record(res.account.id, "google.linked", "user", res.account.id, f"via={res.linked}")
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
        if google_only(services, acct):          # the policy changed after the password step
            return jsonify(error="google_required", detail="this server requires Google sign-in for your account"), 403
        out = dict(account=_public(acct), csrf_token=_login(acct), **_nudge(acct))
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
        if services.auth.google_required():
            return jsonify(error="google_required", detail="this server requires Google sign-in: sign up with Google"), 403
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
