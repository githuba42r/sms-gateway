"""Masked account label the phone shows ("which account is this paired to?"). Never the account id."""
from __future__ import annotations

from .db.repos import Account

ELLIPSIS = "…"


def _head(s: str) -> str:
    return s[:1] if len(s) <= 3 else s[:2]


def account_display(account: Account) -> str:
    """Email when set (``ph…@aspedia.net``), else the username (``me…``). Names of 3 chars or fewer keep 1 char."""
    if account.email and "@" in account.email:
        local, _, domain = account.email.partition("@")
        return f"{_head(local)}{ELLIPSIS}@{domain}"
    return f"{_head(account.username)}{ELLIPSIS}"
