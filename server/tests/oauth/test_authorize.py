"""GET/POST /oauth/authorize (spec §3.1, §3.2): parameter checks, never redirecting to a bad client, login round trip, admin refused,
consent page hardening, CSRF, the signed hidden request, allow / deny, rate limit, audit."""
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from web.test_icon_lint import lint_html

from .conftest import REDIRECT, Ext

VECTORS = json.loads((Path(__file__).resolve().parents[3] / "docs" / "test-vectors-extension-oauth.json").read_text())


def _loc(r):
    return urlsplit(r.headers["Location"]), parse_qs(urlsplit(r.headers["Location"]).query)


@pytest.mark.parametrize("over", [{"client_id": "other"}, {"client_id": None}, {"redirect_uri": None}]
                         + [{"redirect_uri": u} for u in VECTORS["redirect_uris"]["invalid"]]
                         + [{"redirect_uri": REDIRECT + "a" * 250}])
def test_bad_client_or_redirect_is_a_page_never_a_redirect(w, ext, over):
    for cl in (w.client, w.app.test_client()):
        r = cl.get(ext.authorize_url(**over))
        assert r.status_code == 400 and "Location" not in r.headers
        assert "invalid_client" in r.get_data(as_text=True)
        assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("uri", VECTORS["redirect_uris"]["valid"])
def test_valid_redirect_uris(w, ext, uri):
    r = w.client.get(ext.authorize_url(redirect_uri=uri))
    assert r.status_code == 200, uri


@pytest.mark.parametrize("over", [
    {"response_type": "token"}, {"response_type": None}, {"code_challenge_method": "plain"}, {"code_challenge_method": None},
    {"code_challenge": None}, {"code_challenge": "short"}, {"code_challenge": "A" * 42 + "="}, {"code_challenge": "A" * 44},
    {"key_thumbprint": None}, {"key_thumbprint": "x" * 42}, {"key_thumbprint": "+" * 43},
    {"scope": "admin"}, {"scope": "read admin"}, {"scope": ""}, {"scope": "read read"}, {"scope": "read  send"},
    {"label": ""}, {"label": "a" * 41}, {"label": "<script>"}])
def test_other_bad_parameters_redirect_with_invalid_request(w, ext, over):
    for cl in (w.client, w.app.test_client()):                 # signed in or not: the request is refused first
        r = cl.get(ext.authorize_url(**over))
        assert r.status_code == 302, over
        u, q = _loc(r)
        assert f"{u.scheme}://{u.netloc}{u.path}" == REDIRECT
        assert q == {"error": ["invalid_request"], "state": [ext.state]}


@pytest.mark.parametrize("state", [None, "", "x" * 257, "a\nb"])
def test_bad_state_redirects_without_echoing_it(w, ext, state):
    r = w.client.get(ext.authorize_url(state=state))
    assert r.status_code == 302 and _loc(r)[1] == {"error": ["invalid_request"]}


def test_scope_subset_and_label_reach_the_consent_text(w, ext):
    html = w.client.get(ext.authorize_url(scope="read")).get_data(as_text=True)
    card = html.split("<h1>")[1].split("</section>")[0]
    assert "to read your messages" in card and "send" not in card.lower()
    html = w.client.get(ext.authorize_url()).get_data(as_text=True)
    assert "Browser extension (Chrome on Linux)" in html and "send and read your messages" in html
    assert "It is tied to this browser. You can revoke it under Account &gt; API tokens." in html


def test_not_signed_in_goes_to_login_with_next_and_comes_back(w, ext):
    anon = w.app.test_client()
    url = ext.authorize_url()
    r = anon.get(url)
    assert r.status_code == 302 and r.headers["Location"] == "/login?next=" + quote(url, safe="")
    page = anon.get(r.headers["Location"])
    assert page.status_code == 200
    m = re.search(r'data-next="([^"]+)"', page.get_data(as_text=True))
    assert m and m.group(1).replace("&amp;", "&") == url
    # signing in (what login.js does) and following next lands on the consent page
    from e2e_helpers import USER_PW
    assert anon.post("/api/v1/auth/login", json={"username": "alice", "password": USER_PW}).status_code == 200
    r = anon.get("/login?next=" + quote(url, safe=""))
    assert r.status_code == 302 and r.headers["Location"] == url
    assert anon.get(url).status_code == 200


def test_admin_is_refused(w, ext):
    r = w.admin.get(ext.authorize_url())
    assert r.status_code == 403 and "admin_cannot_use_user_features" in r.get_data(as_text=True)
    assert "Location" not in r.headers and 'name="request"' not in r.get_data(as_text=True)


def test_consent_page_is_hardened_and_lint_clean(w, ext):
    r = w.client.get(ext.authorize_url())
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"
    csp = r.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp and "unsafe-inline" not in csp
    html = r.get_data(as_text=True)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline script"
    assert not lint_html(html, "/oauth/authorize")
    assert ext.verifier not in html and ext.challenge not in html.split('name="request"')[0]


def test_post_needs_session_and_csrf(w, ext):
    sealed, csrf = ext.consent()
    r = w.client.post("/oauth/authorize", data={"request": sealed, "decision": "allow"})
    assert r.status_code == 403 and "CSRF" in r.get_data(as_text=True)
    r = w.client.post("/oauth/authorize", data={"request": sealed, "csrf_token": "x" * 43, "decision": "allow"})
    assert r.status_code == 403
    r = w.app.test_client().post("/oauth/authorize", data={"request": sealed, "csrf_token": csrf, "decision": "allow"})
    assert r.status_code == 401 and "Location" not in r.headers
    assert w.ns.repos.audit.list(action="oauth.authorize") == []


def _flip(s):
    return s[:5] + ("A" if s[5] != "A" else "B") + s[6:]


def test_edited_expired_or_foreign_hidden_request_is_refused(w, ext):
    sealed, csrf = ext.consent()
    body, mac = sealed.split(".")
    for bad in (_flip(sealed), body + "." + _flip(mac), "x", "", "a.b.c"):
        r = w.client.post("/oauth/authorize", data={"request": bad, "csrf_token": csrf, "decision": "allow"})
        assert r.status_code == 400 and "Location" not in r.headers, bad
    # Bob's consent form cannot be posted by Alice
    bob_cl, _, _ = w.other_user("bob")
    bsealed, _ = Ext(w).consent(bob_cl)
    r = w.client.post("/oauth/authorize", data={"request": bsealed, "csrf_token": csrf, "decision": "allow"})
    assert r.status_code == 400
    w.clock.t += 301
    r = w.client.post("/oauth/authorize", data={"request": sealed, "csrf_token": csrf, "decision": "allow"})
    assert r.status_code == 400


def test_deny_and_allow(w, ext):
    r = ext.decide("deny")
    assert r.status_code == 302
    u, q = _loc(r)
    assert f"{u.scheme}://{u.netloc}{u.path}" == REDIRECT and q == {"error": ["access_denied"], "state": [ext.state]}
    r = ext.decide("allow")
    u, q = _loc(r)
    assert set(q) == {"code", "state"} and len(q["code"][0]) == 43 and r.headers["Cache-Control"] == "no-store"
    rows = [e for e in w.ns.services.audit.list(limit=50) if e["action"] == "oauth.authorize"]
    assert len(rows) == 1 and rows[0]["actor_id"] == w.acct.id
    assert q["code"][0] not in json.dumps(rows) and "Chrome on Linux" in rows[0]["detail"]
    import hashlib
    stored = w.ns.engine.connect().exec_driver_sql("SELECT code_hash FROM oauth_codes").scalars().all()
    assert stored == [hashlib.sha256(q["code"][0].encode()).hexdigest()]


def test_allow_rate_limit_per_account(w, ext):
    sealed, csrf = ext.consent()
    codes = [w.client.post("/oauth/authorize", data={"request": sealed, "csrf_token": csrf, "decision": "allow"}).status_code
             for _ in range(21)]
    assert codes[:20] == [302] * 20 and codes[20] == 429


def test_authorize_after_a_phone_approved_web_sign_in(tmp_path):
    """The extension's sign-in window can use the Phone tab of /login: a phone-approved web session reaches the consent page."""
    from phoneauth.conftest import PhoneWorld
    pw = PhoneWorld(tmp_path)
    b = pw.browser()
    assert b.start().status_code == 200
    assert pw.phone.decide().json == {"status": "approved"}
    assert b.complete().status_code == 200
    e = Ext(pw)
    r = b.c.get(e.authorize_url())
    assert r.status_code == 200 and 'name="request"' in r.get_data(as_text=True)
