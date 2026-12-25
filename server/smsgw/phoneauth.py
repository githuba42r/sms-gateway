"""Phone-approved sign-in with number matching (docs/superpowers/specs/2026-12-25-phone-auth-design.md).

A browser (the web login page) starts a request with an email or mobile number. The identifier must
resolve to exactly one active local user account with at least one *ringable* phone (D3); every other case stores a
*phantom* request that answers exactly like a real one and can only expire (D6). The registered phones get an encrypted
``auth`` doorbell (on a background executor, never inside the HTTP request) carrying the request, the correct number and a
single-use per-device ``state``; the phone shows three numbers and posts a signed decision. The first decision wins (CAS),
the other phones get ``auth_resolved``. The browser polls ``status`` with its poll secret and finally calls ``complete``,
which creates the session, or asks for the TOTP code first (approval with ``uv=false``).

The same machinery serves a second client kind, ``oauth`` (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §9.1):
the browser extension's ``/oauth/phone/*`` routes start a request that also carries the PKCE challenge and the key thumbprint,
and its ``complete`` yields a one-time OAuth authorization code (``smsgw/oauth.py``) instead of a session. Every step takes the
expected client: a request of one kind is ``not_found`` on the other kind's routes. The phone sees such a request as
``client: "extension"`` with the extension's label. Audit actions of an ``oauth`` request are ``oauth.phone.*``.

Logging rule: request ids are truncated to 8 characters; the identifier, number, state, mobile, IP, user agent and tokens
are never logged. The audit log holds metadata only.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .db.repos import Account, Conflict, Device, LoginRequest, LoginTarget
from .loginindex import e164_or_none
from .mail import normalise_email
from .mms import device_caps
from .phone import normalise_number

log = logging.getLogger(__name__)

REQUEST_TTL_S = 120              # D8
APPROVED_WINDOW_S = 60           # complete must follow an approval within this
CODE_WINDOW_S = 300              # awaiting_code window (§2.4)
RESEND_COOLDOWN_S = 30           # D10
MAX_RINGS_PER_REQUEST = 3        # D10 (the first ring + 2 resends)
RING_CAP_PER_HOUR = 10           # D9, per account (starts + resends)
REFUSALS_TO_SUSPEND = 3          # D9
SUSPEND_S = 3600
MAX_TARGETS = 5                  # D3
MAX_PENDING = 500                # D10, server-wide
PURGE_AFTER_S = 86400            # §2.5
DECISION_SKEW_S = 300            # §3.2 step 5
POLL_INTERVAL_MS = 2000
CAP = "phone_auth"               # heartbeat capability: "Approve sign-ins on this phone" is on
LABEL_RE = re.compile(r"^[A-Za-z0-9 ._()-]{1,40}$")
_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")
TERMINAL = ("completed", "denied", "expired", "cancelled", "superseded")
CLIENTS = ("web", "oauth")
# what the phone is told about the requester (the Android app knows ``web`` and ``extension``)
_DEVICE_CLIENT = {"web": "web", "oauth": "extension"}


def audit_prefix(client: str) -> str:
    return "oauth.phone." if client == "oauth" else "auth.phone."


class PhoneAuthError(Exception):
    def __init__(self, status: int, code: str, retry_after: Optional[int] = None):
        super().__init__(code)
        self.status, self.code, self.retry_after = status, code, retry_after


@dataclass(frozen=True)
class Identifier:
    via: str             # email | mobile
    value: str           # email_norm or E.164
    bucket: str          # rate-limit key: the login index (never the raw value)


@dataclass(frozen=True)
class Completion:
    kind: str                         # session | totp (session: the request is completed; web makes a session, oauth a code)
    account: Optional[Account] = None
    body: Optional[dict] = None
    request: Optional[LoginRequest] = None


def sha256_hex(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _eq(a: Optional[str], b: Optional[str]) -> bool:
    return a is not None and b is not None and hmac.compare_digest(a, b)


def ua_summary(ua: Optional[str]) -> Optional[str]:
    """``Chrome on Linux``: a family + OS summary for the approval screen (never the raw user-agent string)."""
    if not ua:
        return None
    fam = "Browser"
    for needle, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
                         ("Chrome/", "Chrome"), ("CriOS/", "Chrome"), ("Safari/", "Safari")):
        if needle in ua:
            fam = name
            break
    os_ = None
    for needle, name in (("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iPadOS"), ("CrOS", "ChromeOS"),
                         ("Windows", "Windows"), ("Mac OS X", "macOS"), ("Macintosh", "macOS"), ("Linux", "Linux")):
        if needle in ua:
            os_ = name
            break
    return f"{fam} on {os_}" if os_ else fam


class PhoneAuthService:
    def __init__(self, repos, crypto, settings, auth, bell, twofactor, mail, tokens, audit,
                 now: Callable[[], float] = time.time, *, notifier=None, max_workers: int = 4):
        self._r, self._crypto, self._settings, self._auth = repos, crypto, settings, auth
        self._bell, self._tf, self._mail, self._tokens, self._audit = bell, twofactor, mail, tokens, audit
        self._now, self._notify = now, notifier
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="smsgw-phoneauth")
        self._futures: set[Future] = set()
        self._flock = threading.Lock()

    # ---- feature switch ----
    def enabled(self) -> bool:
        """The admin setting AND push messaging configured (D19): without FCM nothing could ring."""
        return bool(self._auth.phone_signin_enabled()) and self._bell.configured()

    def push_ready(self) -> bool:
        return self._bell.configured()

    # ---- background rings ----
    def _submit(self, fn, *a) -> None:
        def run():
            try:
                fn(*a)
            except Exception as e:  # noqa: BLE001
                log.error("phoneauth: ring failed: %s", e.__class__.__name__)
        f = self._pool.submit(run)
        with self._flock:
            self._futures.add(f)
        f.add_done_callback(self._done)

    def _done(self, f: Future) -> None:
        with self._flock:
            self._futures.discard(f)

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Tests: wait until every queued ring has been sent."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._flock:
                pending = list(self._futures)
            if not pending:
                return True
            for f in pending:
                try:
                    f.result(timeout=max(0.01, end - time.monotonic()))
                except Exception:  # noqa: BLE001
                    pass
        return False

    def _ring_auth(self, req_id: str, rings: list[tuple[str, dict]]) -> None:
        for device_id, fields in rings:
            dev = self._r.devices.get(device_id)
            if dev is None:
                continue
            res = self._bell.ring(dev, "auth", f"auth-{uuid.uuid4().hex}", extra=fields)
            log.info("phoneauth: rid=%s ring device=%s result=%s", req_id[:8], device_id[:8], res.status)

    def _ring_resolved(self, req_id: str, device_ids: list[str]) -> None:
        for device_id in device_ids:
            dev = self._r.devices.get(device_id)
            if dev is None:
                continue
            self._bell.ring(dev, "auth_resolved", f"auth-resolved-{uuid.uuid4().hex}", extra={"rid": req_id})

    # ---- encryption helpers ----
    @staticmethod
    def _aad(rid: str, device_id: str, what: str) -> bytes:
        return f"{rid}|{device_id}|{what}".encode()

    def _target_state(self, t: LoginTarget) -> Optional[str]:
        try:
            return self._crypto.decrypt(t.state_enc, self._aad(t.request_id, t.device_id, "st")).decode()
        except Exception:  # noqa: BLE001
            return None

    def _target_mobile(self, t: LoginTarget) -> Optional[str]:
        if not t.mobile_enc:
            return None
        try:
            return self._crypto.decrypt(t.mobile_enc, self._aad(t.request_id, t.device_id, "m")).decode()
        except Exception:  # noqa: BLE001
            return None

    def _auth_fields(self, req: LoginRequest, t: LoginTarget) -> dict:
        return {"rid": req.id, "ts": req.created_ts, "aid": req.account_id, "n": req.number,
                "st": self._target_state(t), "exp": req.expires_ts, "m": self._target_mobile(t)}

    # ---- identifier resolution (§2.1) ----
    def parse_identifier(self, raw: Any) -> Identifier:
        if not isinstance(raw, str):
            raise PhoneAuthError(422, "invalid_identifier")
        v = raw.strip()
        if not v or len(v) > 254:
            raise PhoneAuthError(422, "invalid_identifier")
        if "@" in v:
            try:
                norm = normalise_email(v)
            except ValueError:
                raise PhoneAuthError(422, "invalid_identifier") from None
            return Identifier("email", norm, self._crypto.login_bidx("email|" + norm))
        try:
            e164 = normalise_number(v, self._settings.default_region)
        except ValueError:
            raise PhoneAuthError(422, "invalid_identifier") from None
        return Identifier("mobile", e164, self._crypto.login_bidx(e164))

    def _resolve(self, ident: Identifier) -> Optional[Account]:
        """Exactly one account, else None (D2). Both lookups always run for a number."""
        if ident.via == "email":
            acct = self._r.accounts.by_email(ident.value)
            ids = {acct.id} if acct is not None else set()
        else:
            ids = set(self._r.accounts.ids_by_mobile_bidx(ident.bucket)) | set(self._r.accounts.ids_by_sim_bidx(ident.bucket))
            acct = None
        if len(ids) != 1:
            return None
        return acct if acct is not None else self._r.accounts.get(next(iter(ids)))

    @staticmethod
    def ringable(d: Device) -> bool:
        return (d.status == "active" and bool(d.fcm_token) and bool(d.push_key_enc) and CAP in device_caps(d))

    def _targets_for(self, acct: Optional[Account], now: int) -> list[Device]:
        """The ringable phones of a candidate (D3); [] for anything that must take the phantom path."""
        aid = acct.id if acct is not None else "0" * 32
        devices = self._r.devices.list_for_account(aid)                       # same work either way (D6, review L1)
        rings, _ = self._r.login_requests.count_recent(aid, now - 3600)
        if acct is None or acct.role != "user" or acct.status != "active":
            return []
        if acct.phone_auth_suspended_until and acct.phone_auth_suspended_until > now:
            return []
        if rings >= RING_CAP_PER_HOUR:
            return []
        out = [d for d in devices if self.ringable(d)]
        out.sort(key=lambda d: (d.last_heartbeat_ts or 0, d.created_ts), reverse=True)
        return out[:MAX_TARGETS]

    def _default_sim_number(self, d: Device) -> Optional[str]:
        for s in self._r.devices.list_sims(d.id):
            if s.number_enc and (s.subscription_id == d.default_sim or (d.default_sim is None and s.is_default)):
                try:
                    return e164_or_none(self._crypto.decrypt(s.number_enc, d.id.encode()).decode(),
                                        self._settings.default_region)
                except Exception:  # noqa: BLE001
                    return None
        return None

    # ---- start ----
    def start(self, ident: Identifier, client: str, label: Optional[str], ip: str,
              ua: Optional[str], grant: Optional[tuple[str, str]] = None) -> tuple[dict, Optional[str]]:
        """Returns (response body, binding cookie value for web). The response is identical for phantoms. ``grant`` is
        ``(code_challenge, key_thumbprint)`` for client ``oauth`` (validated by the caller) and None for web."""
        if client not in CLIENTS or (grant is None) != (client != "oauth"):
            raise ValueError("client")
        now = int(self._now())
        if self._r.login_requests.count_pending(now) >= MAX_PENDING:
            raise PhoneAuthError(429, "rate_limited", retry_after=REQUEST_TTL_S)
        acct = self._resolve(ident)
        devices = self._targets_for(acct, now)
        real = bool(devices)
        rid = secrets.token_urlsafe(16)
        poll_secret = secrets.token_urlsafe(32)
        binding = secrets.token_urlsafe(32) if client == "web" else None
        number = 10 + secrets.randbelow(90)
        req = LoginRequest(id=rid, account_id=acct.id if real else None, client=client, label=label,
                           poll_secret_hash=sha256_hex(poll_secret), binding_hash=sha256_hex(binding) if binding else None,
                           number=number, via=ident.via, status="pending", requester_ip=ip[:45],
                           requester_ua=(ua_summary(ua) or "")[:80] or None, rings=1, last_ring_ts=now,
                           created_ts=now, expires_ts=now + REQUEST_TTL_S, ident_bidx=ident.bucket,
                           code_challenge=grant[0] if grant else None, key_thumbprint=grant[1] if grant else None)
        targets = []
        if not devices:     # a phantom does a throwaway target encryption too (review L1: narrows the timing gap)
            self._crypto.encrypt(secrets.token_urlsafe(16).encode(), self._aad(rid, "0" * 32, "st"))
        for d in devices:
            st = secrets.token_urlsafe(16)
            m = ident.value if ident.via == "mobile" else self._default_sim_number(d)
            targets.append(LoginTarget(
                request_id=rid, device_id=d.id, state_hash=sha256_hex(st),
                state_enc=self._crypto.encrypt(st.encode(), self._aad(rid, d.id, "st")),
                mobile_enc=self._crypto.encrypt(m.encode(), self._aad(rid, d.id, "m")) if m else None))
        # supersession is per identifier for phantoms and real requests alike (review H1); the real requests it ends or
        # retires (one ringing request per account) are resolved on their phones
        resolved = self._r.login_requests.create(req, targets)
        for old in resolved:
            self._submit(self._ring_resolved, old, [t.device_id for t in self._r.login_requests.targets(old)])
        if real:
            self._submit(self._ring_auth, rid, [(t.device_id, self._auth_fields(req, t)) for t in targets])
            log.info("phoneauth: rid=%s started targets=%d", rid[:8], len(targets))
        if client == "oauth":       # phantom or real alike (the same write either way); ids only, never the identifier
            self._audit.record(req.account_id, "oauth.phone.start", "login_request", rid[:8], f"via={ident.via}")
        body = {"request_id": rid, "number_to_match": number, "expires_in": REQUEST_TTL_S,
                "poll_secret": poll_secret, "poll_interval_ms": POLL_INTERVAL_MS}
        return body, binding

    # ---- browser side ----
    def _by_secret(self, rid: str, secret: Optional[str], client: str) -> LoginRequest:
        """The request with this id and poll secret, of the client kind the route serves (else ``not_found``: a web request
        is never completed by the extension's routes, nor an extension request by the web's)."""
        if not isinstance(rid, str) or not (16 <= len(rid) <= 32) or not _B64URL.match(rid):
            raise PhoneAuthError(404, "not_found")
        req = self._r.login_requests.get(rid)
        if req is None or not isinstance(secret, str) or not _eq(sha256_hex(secret), req.poll_secret_hash):
            raise PhoneAuthError(404, "not_found")
        if req.client != client:
            raise PhoneAuthError(404, "not_found")
        return req

    def _settle(self, req: LoginRequest, now: int) -> LoginRequest:
        """Lazy expiry: a request whose window has passed becomes ``expired`` (conditional update)."""
        expired = ((req.status == "pending" and now >= req.expires_ts)
                   or (req.status == "approved" and now > (req.decided_ts or req.expires_ts) + APPROVED_WINDOW_S)
                   or (req.status == "awaiting_code" and now > (req.code_deadline_ts or 0)))
        if expired and self._r.login_requests.transition(req.id, (req.status,), "expired"):
            if req.status == "pending" and req.account_id is not None:
                self._submit(self._ring_resolved, req.id, [t.device_id for t in self._r.login_requests.targets(req.id)])
        return self._r.login_requests.get(req.id) if expired else req

    def _check_binding(self, req: LoginRequest, binding: Optional[str]) -> None:
        if req.client == "web" and not self.binding_matches(req, binding):
            raise PhoneAuthError(403, "binding_mismatch")

    @staticmethod
    def binding_matches(req: LoginRequest, binding: Optional[str]) -> bool:
        """The web binding cookie belongs to this request (the route refreshes a matching cookie with each step's answer)."""
        return isinstance(binding, str) and _eq(sha256_hex(binding), req.binding_hash)

    @staticmethod
    def _resend_in(req: LoginRequest, now: int) -> int:
        if req.status != "pending":
            return 0
        if req.rings >= MAX_RINGS_PER_REQUEST:
            return max(0, req.expires_ts - now)
        return max(0, (req.last_ring_ts or 0) + RESEND_COOLDOWN_S - now)

    def status(self, rid: str, secret: Optional[str], gate: Optional[Callable[[LoginRequest], None]] = None,
               client: str = "web") -> dict:
        """``gate(req)`` runs once the id and poll secret check out (the per-request rate limit: an attacker-chosen id must
        not create limiter keys, review L2; and the binding cookie refresh)."""
        now = int(self._now())
        req = self._by_secret(rid, secret, client)
        if gate is not None:
            gate(req)
        req = self._settle(req, now)
        if req.status == "awaiting_code":
            left = (req.code_deadline_ts or now) - now
        elif req.status == "approved":
            left = (req.decided_ts or now) + APPROVED_WINDOW_S - now
        else:
            left = req.expires_ts - now
        return {"status": req.status, "expires_in": max(0, left) if req.status not in TERMINAL else 0,
                "resend_in": self._resend_in(req, now)}

    def resend(self, rid: str, secret: Optional[str], client: str = "web") -> dict:
        now = int(self._now())
        req = self._settle(self._by_secret(rid, secret, client), now)
        if req.status != "pending":
            raise PhoneAuthError(409, "not_pending")
        over_cap = False
        if req.account_id is not None:
            rings, _ = self._r.login_requests.count_recent(req.account_id, now - 3600)
            over_cap = rings >= RING_CAP_PER_HOUR
        if not self._r.login_requests.ring(rid, now, RESEND_COOLDOWN_S, MAX_RINGS_PER_REQUEST):
            raise PhoneAuthError(429, "rate_limited", retry_after=max(1, self._resend_in(req, now)))
        if req.account_id is not None and not over_cap:        # over the hourly cap: answered the same, nothing rings
            targets = [t for t in self._r.login_requests.targets(rid) if not t.used]
            self._submit(self._ring_auth, rid, [(t.device_id, self._auth_fields(req, t)) for t in targets])
        return {"resend_in": RESEND_COOLDOWN_S}

    def cancel(self, rid: str, secret: Optional[str], binding: Optional[str], client: str = "web") -> dict:
        req = self._by_secret(rid, secret, client)
        self._check_binding(req, binding)
        if self._r.login_requests.transition(rid, ("pending",), "cancelled") and req.account_id is not None:
            self._submit(self._ring_resolved, rid, [t.device_id for t in self._r.login_requests.targets(rid)])
        return {"ok": True}

    def _totp_step(self, acct: Account) -> dict:
        return {"totp_required": True, "email_recovery": bool(self._mail.configured()),
                "challenge": self._tf.issue_challenge(acct)}

    def complete(self, rid: str, secret: Optional[str], binding: Optional[str], body: dict,
                 client: str = "web") -> Completion:
        """``session``: the request is now ``completed`` (the caller makes the web session or, for ``oauth``, the code)."""
        now = int(self._now())
        req = self._by_secret(rid, secret, client)
        self._check_binding(req, binding)
        req = self._settle(req, now)
        if req.status == "expired":
            raise PhoneAuthError(410, "expired")
        if req.status not in ("approved", "awaiting_code") or req.account_id is None:
            raise PhoneAuthError(409, "not_approved")
        acct = self._r.accounts.get(req.account_id)
        if acct is None or acct.status != "active" or acct.role != "user":
            self._r.login_requests.transition(rid, (req.status,), "expired")
            raise PhoneAuthError(410, "expired")
        remaining = None
        if req.status == "approved":
            if acct.totp_enabled and not req.uv:
                if not self._r.login_requests.transition(rid, ("approved",), "awaiting_code",
                                                         code_deadline_ts=now + CODE_WINDOW_S):
                    raise PhoneAuthError(409, "not_approved")
                return Completion("totp", acct, self._totp_step(acct))
            if not self._r.login_requests.transition(rid, ("approved",), "completed", completed_ts=now):
                raise PhoneAuthError(409, "not_approved")
        elif not acct.totp_enabled:   # awaiting_code, but two-factor was turned off since (the emailed recovery link)
            if not self._r.login_requests.transition(rid, ("awaiting_code",), "completed", completed_ts=now):
                raise PhoneAuthError(409, "not_approved")
        else:   # awaiting_code (§2.4)
            code, rec = body.get("code"), body.get("recovery_code")
            if not (isinstance(code, str) and code.strip()) and not (isinstance(rec, str) and rec.strip()):
                return Completion("totp", acct, self._totp_step(acct))
            res = self._tf.check(acct.id, code=code, recovery_code=rec)       # shared lockout (reserve inside)
            if not res.ok:
                raise PhoneAuthError(401, "invalid credentials")
            self._tf.clear_failures(acct.id)
            if not self._r.login_requests.transition(rid, ("awaiting_code",), "completed", completed_ts=now):
                raise PhoneAuthError(409, "not_approved")
            if res.via == "recovery":
                remaining = res.remaining
        self._audit.record(acct.id, audit_prefix(req.client) + "complete", "login_request", rid[:8], f"client={req.client}")
        log.info("phoneauth: rid=%s completed client=%s", rid[:8], req.client)
        extra = {"recovery_codes_remaining": remaining} if remaining is not None else {}
        return Completion("session", acct, extra, req)

    # ---- device side (§3.2) ----
    def _target_for(self, device: Device, rid: str) -> tuple[LoginRequest, LoginTarget]:
        req = self._r.login_requests.get(rid) if isinstance(rid, str) and len(rid) <= 32 else None
        if req is None or req.account_id is None or req.account_id != device.account_id:
            raise PhoneAuthError(404, "not_found")
        t = self._r.login_requests.target(rid, device.id)
        if t is None:
            raise PhoneAuthError(404, "not_found")
        return req, t

    def _view(self, req: LoginRequest, t: LoginTarget) -> dict:
        live = req.status == "pending" and not t.used
        return {"request_id": req.id, "status": req.status, "client": _DEVICE_CLIENT.get(req.client, req.client),
                "label": req.label,
                "requester": {"ip": req.requester_ip, "ua": req.requester_ua}, "ts": req.created_ts,
                "exp": req.expires_ts, "account_id": req.account_id, "n": req.number,
                "st": self._target_state(t) if live else None, "m": self._target_mobile(t),
                "server": self._settings.public_url}

    def device_view(self, device: Device, rid: str) -> dict:
        req, t = self._target_for(device, rid)
        req = self._settle(req, int(self._now()))
        return self._view(req, t)

    def pending_for_device(self, device: Device) -> list[dict]:
        now = int(self._now())
        out = []
        for req in self._r.login_requests.pending_for_device(device.id, now):
            t = self._r.login_requests.target(req.id, device.id)
            if t is not None and req.account_id == device.account_id:
                out.append(self._view(req, t))
        return out

    @staticmethod
    def _parse_decision(b: Any) -> dict:
        def bad():
            raise PhoneAuthError(422, "bad_decision")
        if not isinstance(b, dict):
            bad()
        d, num, ts, uv = b.get("decision"), b.get("chosen_number"), b.get("decided_ts"), b.get("uv")
        if d not in ("approve", "deny") or not isinstance(b.get("account_id"), str) or not isinstance(b.get("state"), str):
            bad()
        if not (b.get("mobile") is None or isinstance(b.get("mobile"), str)) or not isinstance(uv, bool):
            bad()
        if isinstance(ts, bool) or not isinstance(ts, int):
            bad()
        if num is not None and (isinstance(num, bool) or not isinstance(num, int)):
            bad()
        if d == "approve" and num is None:
            bad()
        if b.get("reason") is not None and b.get("reason") not in ("declined", "not_me"):
            bad()
        return b

    def decide(self, device: Device, rid: str, raw: Any) -> dict:
        now = int(self._now())
        b = self._parse_decision(raw)
        if b["account_id"] != device.account_id:                                 # step 2
            raise PhoneAuthError(404, "not_found")
        req, t = self._target_for(device, rid)
        if not _eq(sha256_hex(b["state"]), t.state_hash):                        # step 3
            raise PhoneAuthError(422, "bad_state")
        if t.used:
            raise PhoneAuthError(409, "already_decided")
        req = self._settle(req, now)
        if req.status == "expired":
            raise PhoneAuthError(409, "expired")
        if req.status != "pending":
            raise PhoneAuthError(409, "already_decided")
        if b.get("mobile") != self._target_mobile(t):                            # step 4
            raise PhoneAuthError(422, "bad_mobile")
        if abs(now - b["decided_ts"]) > DECISION_SKEW_S:                         # step 5
            raise PhoneAuthError(422, "bad_ts")
        if not self._r.login_requests.mark_target_used(rid, device.id):          # step 6: single-use state
            raise PhoneAuthError(409, "already_decided")
        if b["decision"] == "approve" and b["chosen_number"] == req.number:
            outcome, reason = "approved", None
            ok = self._r.login_requests.transition(rid, ("pending",), "approved", uv=bool(b["uv"]),
                                                   decided_device_id=device.id, decided_ts=now)
        else:
            outcome = "denied"
            reason = "wrong_number" if b["decision"] == "approve" else (b.get("reason") or "declined")
            ok = self._r.login_requests.transition(rid, ("pending",), "denied", reason=reason,
                                                   decided_device_id=device.id, decided_ts=now)
        if not ok:
            raise PhoneAuthError(409, "already_decided")
        self._audit.record(req.account_id, audit_prefix(req.client) + ("approve" if outcome == "approved" else "deny"),
                           "login_request", rid[:8], f"device={device.id[:8]}" + (f" reason={reason}" if reason else ""))
        log.info("phoneauth: rid=%s decision=%s", rid[:8], outcome if not reason else f"{outcome}:{reason}")
        others = [x.device_id for x in self._r.login_requests.targets(rid) if x.device_id != device.id]
        if others:
            self._submit(self._ring_resolved, rid, others)
        if outcome == "denied":
            self._maybe_suspend(req.account_id, now)
        return {"status": outcome}

    def _maybe_suspend(self, account_id: str, now: int) -> None:
        _, refusals = self._r.login_requests.count_recent(account_id, now - 3600)
        acct = self._r.accounts.get(account_id)
        if acct is None or refusals < REFUSALS_TO_SUSPEND:
            return
        if acct.phone_auth_suspended_until and acct.phone_auth_suspended_until > now:
            return
        self._r.accounts.set_phone_auth_suspended(account_id, now + SUSPEND_S)
        self._audit.record(account_id, "auth.phone.suspended", "account", account_id, f"refusals={refusals} hours=1")
        log.warning("phoneauth: phone sign-in suspended for 1 h after %d refusals", refusals)
        if self._notify is not None and self._mail.configured():
            self._notify("phone_signin_suspended", acct)

    # ---- housekeeping ----
    def purge(self, now: float) -> int:
        return self._r.login_requests.purge_before(int(now) - PURGE_AFTER_S)

    # ---- account mobile (§3.3) ----
    @staticmethod
    def _mobile_aad(acct: Account) -> bytes:
        return acct.id.encode() + b":mobile"

    def account_mobile(self, acct: Account) -> Optional[str]:
        if not acct.mobile_enc:
            return None
        try:
            return self._crypto.decrypt(acct.mobile_enc, self._mobile_aad(acct)).decode()
        except Exception:  # noqa: BLE001
            return None

    def set_account_mobile(self, acct: Account, raw: Any) -> str:
        """Normalised E.164; ValueError for an invalid number, Conflict when another account holds it."""
        if not isinstance(raw, str):
            raise ValueError("invalid")
        e164 = normalise_number(raw, self._settings.default_region)
        self._r.accounts.set_mobile(acct.id, self._crypto.encrypt(e164.encode(), self._mobile_aad(acct)),
                                    self._crypto.login_bidx(e164))
        return e164

    def clear_account_mobile(self, acct: Account) -> None:
        self._r.accounts.set_mobile(acct.id, None, None)

    def account_summary(self, acct: Account) -> dict:
        devices = [d for d in self._r.devices.list_for_account(acct.id) if d.status != "revoked"]
        sims = sum(1 for d in devices for s in self._r.devices.list_sims(d.id) if s.login_bidx)
        return {"mobile": self.account_mobile(acct),
                "phone_signin": {"enabled": self.enabled(), "sim_numbers_known": sims,
                                 "approving_devices": [{"id": d.id, "name": d.name} for d in devices
                                                       if self.ringable(d)]}}

    # ---- admin (§3.4) ----
    def counts(self) -> dict:
        users = [a for a in self._r.accounts.list_all() if a.role == "user"]
        with_sim, approving = set(), set()
        for d in self._r.devices.list_all():
            if d.status == "revoked":
                continue
            if any(s.login_bidx for s in self._r.devices.list_sims(d.id)):
                with_sim.add(d.account_id)
            if self.ringable(d):
                approving.add(d.account_id)
        ids = {a.id for a in users}
        return {"users_with_email": sum(1 for a in users if a.email_norm),
                "users_with_mobile_field": sum(1 for a in users if a.mobile_bidx),
                "users_with_sim_number": len(with_sim & ids), "users_with_approving_phone": len(approving & ids)}


__all__ = ["PhoneAuthService", "PhoneAuthError", "Identifier", "Completion", "LABEL_RE", "ua_summary", "Conflict", "CLIENTS",
           "audit_prefix"]
