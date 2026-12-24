"""The full reverse-proxy configs shown on /admin/auth (step 5) and in docs/self-hosting.md.

ONE source: smsgw/web/snippets/nginx-full.conf and Caddyfile-full, with the login-page policy substituted from
``csp_docs.override_policy`` (itself checked against the real response headers by tests/web/test_csp_docs.py).
Documentation only: nothing here influences a header the app sends.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from . import csp_docs

_DIR = Path(__file__).parent / "snippets"
MARKER = "@@CSP_OVERRIDE@@"


def _render(name: str, auth_domain: Optional[str]) -> str:
    text = (_DIR / name).read_text(encoding="utf-8")
    if text.count(MARKER) != 1:
        raise ValueError(f"{name}: expected exactly one {MARKER} marker")
    return text.replace(MARKER, csp_docs.override_policy(auth_domain))


def nginx_full(auth_domain: Optional[str] = None) -> str:
    return _render("nginx-full.conf", auth_domain)


def caddy_full(auth_domain: Optional[str] = None) -> str:
    return _render("Caddyfile-full", auth_domain)
