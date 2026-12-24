"""The login-page Content-Security-Policy as the setup instructions print it.

This is documentation support only: it never changes what the app sends (that is the ``after_request`` hook in
``smsgw/api/web.py``, untouched). The strings are derived from the same constants the app uses, and
tests/web/test_csp_docs.py asserts they equal the real response headers, so the instructions cannot rot.
"""
from __future__ import annotations

from typing import Optional

from ..api.web import CSP, CSP_BASE, FIREBASE_CONNECT

AUTH_DOMAIN_PLACEHOLDER = "<authDomain>"
GOOGLE_SCRIPT_HOST = "https://apis.google.com"


def strict_policy() -> str:
    """Sent on every page, and on /login when Google sign-in is not offered."""
    return CSP


def login_policy_with_google(auth_domain: Optional[str] = None) -> str:
    """What /login sends today when Google sign-in is offered (the same text as the hook in web.py builds)."""
    host = auth_domain or AUTH_DOMAIN_PLACEHOLDER
    return (CSP_BASE + f"; connect-src 'self' {FIREBASE_CONNECT}; "
            f"frame-src https://{host} https://accounts.google.com; frame-ancestors 'none'")


def override_policy(auth_domain: Optional[str] = None) -> str:
    """The replacement a reverse proxy sends for /login only: today's policy plus the Google script host."""
    today = login_policy_with_google(auth_domain)
    if "script-src 'self';" not in today:
        raise RuntimeError("the /login policy no longer contains \"script-src 'self';\": update csp_docs.override_policy")
    return today.replace("script-src 'self';", f"script-src 'self' {GOOGLE_SCRIPT_HOST};", 1)
