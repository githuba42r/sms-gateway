"""Browser-extension registration by OAuth 2.0 authorization code + PKCE (RFC 7636, S256 only), issuing a key-bound
extension token (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §2, §3.1-§3.3, §6).

One public client (``smsgw-extension``) with browser-extension redirect URLs only. The consent form carries a server-signed,
5-minute copy of the validated request (nothing the browser edits is trusted again). Codes are 32 random bytes, stored as
SHA-256 only, valid 60 s, single use; a second redemption revokes the token the code produced (RFC 6749 §10.5). Every
code / verifier / redirect / key / proof mismatch at the token endpoint is the same ``invalid_grant``.

Logging rule: codes, verifiers, states, tokens, keys and signatures are never logged or audited (thumbprint prefix 8 only).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlencode

from .db.repos import OAuthCode
from .db.sql_common import new_id
from .keyproof import KeyProof, b64url, b64url_decode, parse_public_key, thumbprint
from .phoneauth import LABEL_RE

log = logging.getLogger(__name__)

CLIENT_ID = "smsgw-extension"
# §9.1: the redirect_uri of a code granted by a phone approval (``/oauth/phone/*``). Matched exactly at the token endpoint like any
# redirect_uri; it is not a URL and nothing is ever redirected to it.
PHONE_REDIRECT = "urn:smsgw:phone"
CODE_TTL_S = 60
CONSENT_TTL_S = 300
PURGE_AFTER_S = 86400
SCOPES = ("read", "send")
_REDIRECT = re.compile(r"^https://(?:[a-p]{32}\.chromiumapp\.org|[0-9a-f]{16,64}\.extensions\.allizom\.org)/[A-Za-z0-9_/-]*$")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_B64_43 = re.compile(r"^[A-Za-z0-9_-]{43}$")
_STATE = re.compile(r"^[\x20-\x7e]{1,256}$")


class OAuthPageError(Exception):
    """Authorize: a bad client_id / redirect_uri. Rendered as a page, never a redirect."""


class OAuthRedirectError(Exception):
    """Authorize: any other bad parameter; redirect to the (valid) redirect_uri with ``error``."""

    def __init__(self, redirect_uri: str, state: Optional[str], error: str = "invalid_request"):
        super().__init__(error)
        self.redirect_uri, self.state, self.error = redirect_uri, state, error


class OAuthTokenError(Exception):
    def __init__(self, status: int, error: str):
        super().__init__(error)
        self.status, self.error = status, error


@dataclass(frozen=True)
class PhoneGrantRequest:
    """The OAuth half of ``POST /oauth/phone/start`` (§9.1), validated like the authorize query (§3.1)."""
    code_challenge: str
    key_thumbprint: str
    label: Optional[str]


def parse_phone_start(body: Mapping[str, Any]) -> PhoneGrantRequest:
    """``401 invalid_client`` for a wrong ``client_id``, ``400 invalid_request`` for any other bad OAuth field (the identifier is
    the phone sign-in's to judge)."""
    if body.get("client_id") != CLIENT_ID:
        raise OAuthTokenError(401, "invalid_client")
    bad = OAuthTokenError(400, "invalid_request")
    challenge, thumb, label = body.get("code_challenge"), body.get("key_thumbprint"), body.get("label")
    if body.get("code_challenge_method") != "S256":
        raise bad
    for v in (challenge, thumb):
        if not isinstance(v, str) or not _B64_43.match(v) or b64url_decode(v) is None:
            raise bad
    if label is not None and (not isinstance(label, str) or not LABEL_RE.match(label)):
        raise bad
    return PhoneGrantRequest(challenge, thumb, label)


@dataclass(frozen=True)
class AuthorizeRequest:
    redirect_uri: str
    state: str
    code_challenge: str
    key_thumbprint: str
    scopes: tuple
    label: Optional[str]

    def as_dict(self) -> dict:
        return {"redirect_uri": self.redirect_uri, "state": self.state, "code_challenge": self.code_challenge,
                "key_thumbprint": self.key_thumbprint, "scopes": list(self.scopes), "label": self.label}


def valid_redirect(uri: Any) -> bool:
    return isinstance(uri, str) and len(uri) <= 255 and bool(_REDIRECT.match(uri))


def s256(verifier: str) -> str:
    return b64url(hashlib.sha256(verifier.encode("ascii")).digest())


def redirect_url(redirect_uri: str, **params: Optional[str]) -> str:
    return redirect_uri + "?" + urlencode({k: v for k, v in params.items() if v is not None})


def parse_authorize(args: Mapping[str, str]) -> AuthorizeRequest:
    """Validates the authorize query (§3.1). OAuthPageError for client/redirect, else OAuthRedirectError."""
    if args.get("client_id") != CLIENT_ID or not valid_redirect(args.get("redirect_uri")):
        raise OAuthPageError()
    redirect_uri = args["redirect_uri"]
    state = args.get("state")
    if not isinstance(state, str) or not _STATE.match(state):
        raise OAuthRedirectError(redirect_uri, None)
    bad = OAuthRedirectError(redirect_uri, state)
    if args.get("response_type") != "code" or args.get("code_challenge_method") != "S256":
        raise bad
    challenge, thumb = args.get("code_challenge") or "", args.get("key_thumbprint") or ""
    if not _B64_43.match(challenge) or b64url_decode(challenge) is None:
        raise bad
    if not _B64_43.match(thumb) or b64url_decode(thumb) is None:
        raise bad
    scope = args.get("scope")
    if scope is None:
        scopes = SCOPES
    else:
        parts = scope.split(" ")
        if not parts or any(p not in SCOPES for p in parts) or len(set(parts)) != len(parts):
            raise bad
        scopes = tuple(sorted(parts))
    label = args.get("label")
    if label is not None and not LABEL_RE.match(label):
        raise bad
    return AuthorizeRequest(redirect_uri, state, challenge, thumb, scopes, label)


class OAuthService:
    def __init__(self, repos, tokens, audit, key_proof: KeyProof, master_key: bytes,
                 now: Callable[[], float] = time.time):
        self._r, self._tokens, self._audit, self._proof, self._now = repos, tokens, audit, key_proof, now
        self._sign_key = hmac.new(master_key, b"smsgw|oauth-consent", hashlib.sha256).digest()

    # ---- the signed hidden copy of the consent request (§3.1) ----
    def seal(self, req: AuthorizeRequest, account_id: str) -> str:
        body = json.dumps({"p": req.as_dict(), "aid": account_id, "iat": int(self._now())},
                          separators=(",", ":"), sort_keys=True).encode()
        mac = hmac.new(self._sign_key, body, hashlib.sha256).digest()
        return b64url(body) + "." + b64url(mac)

    def unseal(self, sealed: Any, account_id: str) -> Optional[AuthorizeRequest]:
        if not isinstance(sealed, str) or len(sealed) > 4096 or sealed.count(".") != 1:
            return None
        b, m = sealed.split(".")
        body, mac = b64url_decode(b), b64url_decode(m)
        if body is None or mac is None or not hmac.compare_digest(mac, hmac.new(self._sign_key, body, hashlib.sha256).digest()):
            return None
        try:
            d = json.loads(body)
            p = d["p"]
            if d["aid"] != account_id or not (0 <= int(self._now()) - int(d["iat"]) <= CONSENT_TTL_S):
                return None
            return AuthorizeRequest(p["redirect_uri"], p["state"], p["code_challenge"], p["key_thumbprint"],
                                    tuple(p["scopes"]), p["label"])
        except (ValueError, KeyError, TypeError):
            return None

    # ---- allow (§3.2) ----
    def _new_code(self, account_id: str, challenge: str, thumb: str, redirect_uri: str, scopes, label: Optional[str]) -> str:
        now = int(self._now())
        self._r.oauth_codes.purge_before(now - PURGE_AFTER_S)          # opportunistic housekeeping
        code = secrets.token_urlsafe(32)
        self._r.oauth_codes.create(OAuthCode(
            id=new_id(), code_hash=hashlib.sha256(code.encode()).hexdigest(), account_id=account_id,
            code_challenge=challenge, key_thumbprint=thumb, redirect_uri=redirect_uri,
            scopes=" ".join(scopes), expires_ts=now + CODE_TTL_S, created_ts=now, label=label))
        return code

    def create_code(self, account_id: str, req: AuthorizeRequest) -> str:
        code = self._new_code(account_id, req.code_challenge, req.key_thumbprint, req.redirect_uri, req.scopes, req.label)
        self._audit.record(account_id, "oauth.authorize", "account", account_id, f"label={req.label or '-'}")
        return code

    # ---- the phone grant (§9.1) ----
    def phone_code(self, account_id: str, code_challenge: Optional[str], key_thumbprint: Optional[str],
                   label: Optional[str]) -> dict:
        """The one-time code for a completed ``oauth`` phone sign-in request: bound to its challenge, thumbprint and label, scopes
        ``read send``, redirect ``urn:smsgw:phone``. The phone approval (audited ``oauth.phone.approve``) is the consent."""
        if not code_challenge or not key_thumbprint:
            raise ValueError("not an oauth request")
        code = self._new_code(account_id, code_challenge, key_thumbprint, PHONE_REDIRECT, SCOPES, label)
        return {"code": code, "expires_in": CODE_TTL_S}

    # ---- token (§3.3) ----
    def redeem(self, body: Any, headers: Mapping[str, str], paths: tuple, raw_body: bytes) -> dict:
        if not isinstance(body, dict):
            raise OAuthTokenError(400, "invalid_request")
        gt = body.get("grant_type")
        if not isinstance(gt, str):
            raise OAuthTokenError(400, "invalid_request")
        if gt != "authorization_code":
            raise OAuthTokenError(400, "unsupported_grant_type")
        names = ("code", "code_verifier", "redirect_uri", "client_id", "public_key")
        if any(not isinstance(body.get(n), str) for n in names):
            raise OAuthTokenError(400, "invalid_request")
        if body["client_id"] != CLIENT_ID:
            raise OAuthTokenError(401, "invalid_client")
        grant = OAuthTokenError(400, "invalid_grant")
        code, verifier, redirect_uri, public_key = (body[n] for n in ("code", "code_verifier", "redirect_uri", "public_key"))
        if not _B64_43.match(code) or not _VERIFIER.match(verifier) or parse_public_key(public_key) is None:
            raise grant
        thumb = thumbprint(public_key)
        now = self._now()
        if self._proof.check(public_key, headers, "POST", paths, raw_body, now, "oauth:" + thumb) is not None:
            raise grant
        minted: dict = {}

        def accept(c: OAuthCode):
            ok = (hmac.compare_digest(c.redirect_uri, redirect_uri)
                  & hmac.compare_digest(c.code_challenge, s256(verifier))
                  & hmac.compare_digest(c.key_thumbprint, thumb))
            acct = self._r.accounts.get(c.account_id)
            if not ok or acct is None or acct.status != "active" or acct.role != "user":
                return None
            label = self._tokens.extension_label(c.label)
            raw, row = self._tokens.mint(c.account_id, set(c.scopes.split(" ")), None, label, bound_key=public_key,
                                         kind="extension")
            minted["raw"] = raw
            return row

        outcome, c, extra = self._r.oauth_codes.redeem(hashlib.sha256(code.encode()).hexdigest(), int(now), accept)
        if outcome == "reused":
            self._audit.record(c.account_id, "oauth.code.reuse", "token", extra, "revoked=" + ("yes" if extra else "no"))
            log.warning("oauth: an authorization code was redeemed twice; its token was revoked")
            raise grant
        if outcome != "issued":
            raise grant
        tok = extra
        via = "phone" if c.redirect_uri == PHONE_REDIRECT else "browser"
        for old_id in self._tokens.enforce_extension_cap(tok.account_id, tok.id):
            self._audit.record(tok.account_id, "token.revoke.cap", "token", old_id)
        self._audit.record(tok.account_id, "oauth.token.issue", "token", tok.id, f"key={thumb[:8]} via={via}")
        self._audit.record(tok.account_id, "token.bound", "token", tok.id, f"via=oauth key={thumb[:8]}")
        return {"access_token": minted["raw"], "token_type": "key-bound", "scope": " ".join(sorted(tok.scopes)),
                "token_id": tok.id, "label": tok.label, "key_thumbprint": thumb}


__all__ = ["OAuthService", "OAuthPageError", "OAuthRedirectError", "OAuthTokenError", "AuthorizeRequest", "parse_authorize",
           "valid_redirect", "redirect_url", "s256", "CLIENT_ID", "CODE_TTL_S", "CONSENT_TTL_S", "PHONE_REDIRECT",
           "PhoneGrantRequest", "parse_phone_start"]
