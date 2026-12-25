"""Browser-extension registration by OAuth 2.0 authorization code + PKCE (RFC 7636, S256 only), issuing a key-bound
extension token (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §2, §3.3, §6, §9).

One public client (``smsgw-extension``). The code is granted only by a phone approval (§9.1, user ruling: every extension token
is authorised on the registered phone; the browser-window consent route is gone): ``/oauth/phone/*`` is the web phone sign-in
with client kind ``oauth`` and its ``complete`` calls :meth:`OAuthService.phone_code`. The redirect_uri is the fixed sentinel
``urn:smsgw:phone`` (nothing is ever redirected). Codes are 32 random bytes, stored as SHA-256 only, valid 60 s, single use; a
second redemption revokes the token the code produced (RFC 6749 §10.5). Every code / verifier / redirect / key / proof
mismatch at the token endpoint is the same ``invalid_grant``.

Logging rule: codes, verifiers, states, tokens, keys and signatures are never logged or audited (thumbprint prefix 8 only).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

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
PURGE_AFTER_S = 86400
SCOPES = ("read", "send")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_B64_43 = re.compile(r"^[A-Za-z0-9_-]{43}$")


class OAuthTokenError(Exception):
    def __init__(self, status: int, error: str):
        super().__init__(error)
        self.status, self.error = status, error


def s256(verifier: str) -> str:
    return b64url(hashlib.sha256(verifier.encode("ascii")).digest())


@dataclass(frozen=True)
class PhoneGrantRequest:
    """The OAuth half of ``POST /oauth/phone/start`` (§9.1)."""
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


class OAuthService:
    def __init__(self, repos, tokens, audit, key_proof: KeyProof, now: Callable[[], float] = time.time):
        self._r, self._tokens, self._audit, self._proof, self._now = repos, tokens, audit, key_proof, now

    # ---- the phone grant (§9.1) ----
    def phone_code(self, account_id: str, code_challenge: Optional[str], key_thumbprint: Optional[str],
                   label: Optional[str]) -> dict:
        """The one-time code for a completed ``oauth`` phone sign-in request: bound to its challenge, thumbprint and label, scopes
        ``read send``, redirect ``urn:smsgw:phone``. The phone approval (audited ``oauth.phone.approve``) is the consent."""
        if not code_challenge or not key_thumbprint:
            raise ValueError("not an oauth request")
        now = int(self._now())
        self._r.oauth_codes.purge_before(now - PURGE_AFTER_S)          # opportunistic housekeeping
        code = secrets.token_urlsafe(32)
        self._r.oauth_codes.create(OAuthCode(
            id=new_id(), code_hash=hashlib.sha256(code.encode()).hexdigest(), account_id=account_id,
            code_challenge=code_challenge, key_thumbprint=key_thumbprint, redirect_uri=PHONE_REDIRECT,
            scopes=" ".join(SCOPES), expires_ts=now + CODE_TTL_S, created_ts=now, label=label))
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
            # every code carries redirect urn:smsgw:phone (the only one ever issued); compared exactly, after the claim, so
            # a wrong redirect_uri spends the code like any other mismatch
            ok = (hmac.compare_digest(c.redirect_uri.encode(), redirect_uri.encode())   # bytes: any text a client sends
                  & (c.redirect_uri == PHONE_REDIRECT)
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
        for old_id in self._tokens.enforce_extension_cap(tok.account_id, tok.id):
            self._audit.record(tok.account_id, "token.revoke.cap", "token", old_id)
        self._audit.record(tok.account_id, "oauth.token.issue", "token", tok.id, f"key={thumb[:8]} via=phone")
        self._audit.record(tok.account_id, "token.bound", "token", tok.id, f"via=oauth key={thumb[:8]}")
        return {"access_token": minted["raw"], "token_type": "key-bound", "scope": " ".join(sorted(tok.scopes)),
                "token_id": tok.id, "label": tok.label, "key_thumbprint": thumb}


__all__ = ["OAuthService", "OAuthTokenError", "s256", "CLIENT_ID", "CODE_TTL_S", "PHONE_REDIRECT", "PhoneGrantRequest",
           "parse_phone_start"]
