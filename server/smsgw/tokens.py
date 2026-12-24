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
                       label: str) -> "tuple[str, ApiToken]":
        """Returns (plaintext, stored row)."""
        scopes = set(scopes)
        if not scopes or not scopes <= SCOPES:
            raise ValueError(f"scopes must be a non-empty subset of {sorted(SCOPES)}")
        if device_id is not None:
            dev = self._devices.get(device_id)
            if dev is None or dev.account_id != account_id:
                raise ValueError("device not found for this account")
        raw = PREFIX + secrets.token_urlsafe(32)
        row = self._tokens.create(ApiToken(id=new_id(), account_id=account_id,
                                           token_hash=hash_token(raw), scopes=tuple(sorted(scopes)),
                                           device_id=device_id, label=label,
                                           created_ts=int(self._now())))
        return raw, row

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
