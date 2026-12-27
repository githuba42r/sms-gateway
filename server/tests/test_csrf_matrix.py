"""Task 39 security sweep: every state-changing route reachable with a cookie session refuses a request without the
X-CSRF-Token header (user and admin sessions). Routes that take no session at all (device-signed, the pre-login auth
steps that carry their own proof, the one-time first-run setup) are listed explicitly."""
import re

import pytest

from contacts.conftest import World

# no cookie-session authority: they authenticate by device signature, a credential in the body, or a one-time token (the
# extension OAuth token endpoint: the code + PKCE verifier + key proof; the extension's phone grant: the poll secret)
NO_SESSION = re.compile(r"^/(api/v1/device/|setup$|oauth/token$|oauth/phone/|api/v1/auth/(login|login/firebase|login/totp|signup|invite/accept|"
                        r"invite/claim|verify-email|login/totp/email-recovery|totp/recover|password-reset/request|"
                        r"password-reset/complete)$|api/v1/account/approve(/info)?$)")


def _rules(app):
    for r in app.url_map.iter_rules():
        for m in sorted((r.methods or set()) - {"GET", "HEAD", "OPTIONS"}):
            if not NO_SESSION.match(r.rule):
                yield m, r.rule


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_every_session_mutation_needs_the_csrf_header(w):
    bad, checked = [], 0
    for who, cl in (("user", w.client), ("admin", w.admin)):
        for method, rule in _rules(w.app):
            checked += 1
            url = re.sub(r"<(?:[a-z]+:)?([a-z_]+)>", lambda m: w.dev.device_id if "device" in m.group(1) else "x" * 32,
                         rule)
            r = cl.open(url, method=method, json={})
            if r.status_code < 400 or (r.status_code != 403 and r.status_code not in (404, 405)):
                bad.append((who, method, rule, r.status_code))
            elif r.status_code == 403 and "CSRF" not in r.get_data(as_text=True) and who == "user" \
                    and not rule.startswith(("/api/v1/admin", "/admin")):
                bad.append((who, method, rule, r.status_code, r.get_data(as_text=True)[:80]))
    assert bad == []
    assert checked >= 80, checked                 # 42 mutating session routes x 2 sessions at the time of writing
    assert w.ns.repos.devices.get(w.dev.device_id).status == "active"      # nothing was removed or blocked
