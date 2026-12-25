"""API tokens: plaintext shown once, only the SHA-256 hex is stored."""
from __future__ import annotations

import hashlib
import secrets
import time
from typing import Callable, Optional

from .db.repos import ApiToken, DeviceRepo, TokenRepo
from .db.sql_common import new_id

PREFIX = "smsgw_"
SCOPES = frozenset({"send", "read"})
KINDS = ("api", "extension")
EXTENSION_LABEL = "Browser extension"
MAX_EXTENSION_TOKENS = 10        # live extension tokens per account; the oldest is revoked (phone sign-in §3.1, OAuth §2)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class TokenService:
    def __init__(self, tokens: TokenRepo, devices: DeviceRepo, now: Callable[[], float] = time.time):
        self._tokens = tokens
        self._devices = devices
        self._now = now

    def issue_token(self, account_id: str, scopes: set[str], device_id: Optional[str],
                    label: str) -> str:
        return self.issue_token_ex(account_id, scopes, device_id, label)[0]

    def issue_token_ex(self, account_id: str, scopes: set[str], device_id: Optional[str],
                       label: str, *, bound_key: Optional[str] = None, kind: str = "api") -> "tuple[str, ApiToken]":
        """Returns (plaintext, stored row)."""
        raw, row = self.mint(account_id, scopes, device_id, label, bound_key=bound_key, kind=kind)
        return raw, self._tokens.create(row)

    def mint(self, account_id: str, scopes: set[str], device_id: Optional[str], label: str, *,
             bound_key: Optional[str] = None, kind: str = "api") -> "tuple[str, ApiToken]":
        """(plaintext, row) WITHOUT storing it (the OAuth code redemption inserts it in its own transaction)."""
        if kind not in KINDS:
            raise ValueError("bad token kind")
        scopes = set(scopes)
        if not scopes or not scopes <= SCOPES:
            raise ValueError(f"scopes must be a non-empty subset of {sorted(SCOPES)}")
        if device_id is not None:
            dev = self._devices.get(device_id)
            if dev is None or dev.account_id != account_id:
                raise ValueError("device not found for this account")
        raw = PREFIX + secrets.token_urlsafe(32)
        return raw, ApiToken(id=new_id(), account_id=account_id, token_hash=hash_token(raw), scopes=tuple(sorted(scopes)),
                             device_id=device_id, label=label, created_ts=int(self._now()), bound_key=bound_key, kind=kind)

    @staticmethod
    def extension_label(label: Optional[str]) -> str:
        return f"{EXTENSION_LABEL} ({label})" if label else EXTENSION_LABEL

    def enforce_extension_cap(self, account_id: str, keep_id: str) -> list[str]:
        """At most MAX_EXTENSION_TOKENS live extension tokens per account: revokes the oldest others; returns their ids."""
        live = sorted((t for t in self._tokens.list_for_account(account_id) if not t.revoked and t.kind == "extension"),
                      key=lambda t: (t.created_ts, t.id != keep_id))
        out = []
        while len(live) > MAX_EXTENSION_TOKENS:
            old = live.pop(0)
            if old.id == keep_id:
                continue
            self._tokens.revoke(old.id)
            out.append(old.id)
        return out

    def verify_token(self, raw: str) -> Optional[ApiToken]:
        if not raw or not raw.startswith(PREFIX):
            return None
        tok = self._tokens.by_hash(hash_token(raw))
        if tok is None or tok.revoked:
            return None
        return tok

    @staticmethod
    def allows(token: ApiToken, scope: str, device_id: Optional[str] = None) -> bool:
        if scope not in token.scopes:
            return False
        return token.device_id is None or token.device_id == device_id
