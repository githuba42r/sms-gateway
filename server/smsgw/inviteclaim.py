"""Invitation claim cookie: lets ONE invitation link authorise a Google sign-in with ANY verified Google account.

``POST /api/v1/auth/invite/claim`` checks that the invitation token is live WITHOUT consuming it, then sets this
short-lived signed cookie. The cookie never holds the raw token: only ``{account id, token row id, expiry}``. The
Firebase login consumes that exact token row atomically. Signing key and purpose are separate from every other
signed value (session, half-login challenge)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Callable, Optional

COOKIE_HTTP = "smsgw_invite_claim"
COOKIE_SECURE = "__Host-" + COOKIE_HTTP
TTL_S = 600
PURPOSE = "invite-claim"


def cookie_name(secure: bool) -> str:
    """THE name of the claim cookie. Over https it carries the ``__Host-`` prefix, so a browser only accepts it when it is
    ``Secure``, ``Path=/`` and has no ``Domain``: a sibling vhost on the same parent domain can neither plant nor shadow it.
    Over plain http (where ``Secure`` is impossible) the unprefixed name is used. Every reader, writer and clearer goes
    through this function (via ``InviteClaims.cookie_name``)."""
    return COOKIE_SECURE if secure else COOKIE_HTTP


@dataclass(frozen=True)
class Claim:
    account_id: str
    token_id: str
    exp: int


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class InviteClaims:
    def __init__(self, master_key: bytes, now: Callable[[], float] = time.time, *, secure: bool = False):
        self._key = hmac.new(master_key, b"smsgw|invite-claim", hashlib.sha256).digest()
        self._now, self._secure = now, secure
        self.cookie_name = cookie_name(secure)

    def read(self, request) -> Optional[str]:
        """The raw claim cookie value of a flask request (only the name this deployment uses; the other variant is ignored)."""
        return request.cookies.get(self.cookie_name)

    def sign(self, account_id: str, token_id: str) -> str:
        payload = json.dumps({"p": PURPOSE, "a": account_id, "t": token_id, "e": int(self._now()) + TTL_S},
                             separators=(",", ":")).encode()
        return _b64(payload) + "." + _b64(hmac.new(self._key, payload, hashlib.sha256).digest())

    def verify(self, value: object) -> Optional[Claim]:
        """The claim if the signature, purpose and lifetime are valid, else None (no distinction is made)."""
        try:
            raw_p, raw_s = str(value).split(".")
            payload, sig = _unb64(raw_p), _unb64(raw_s)
            if not hmac.compare_digest(sig, hmac.new(self._key, payload, hashlib.sha256).digest()):
                return None
            d = json.loads(payload)
            if d.get("p") != PURPOSE or int(d["e"]) < int(self._now()):
                return None
            a, t = d["a"], d["t"]
            if not isinstance(a, str) or not isinstance(t, str):
                return None
            return Claim(a, t, int(d["e"]))
        except Exception:  # noqa: BLE001
            return None

    # ---- cookie plumbing (flask response) ----
    def set(self, resp, account_id: str, token_id: str) -> None:
        resp.set_cookie(self.cookie_name, self.sign(account_id, token_id), max_age=TTL_S, httponly=True,
                        secure=self._secure, samesite="Lax", path="/")

    def clear(self, resp) -> None:
        resp.delete_cookie(self.cookie_name, path="/", httponly=True, secure=self._secure, samesite="Lax")
