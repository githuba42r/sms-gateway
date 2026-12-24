"""Task 26 part B: the login-page policy that the setup instructions print is derived in ONE place
(smsgw/web/csp_docs.py) and must equal what the app really sends; the app's own policy is NOT loosened."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CFG = {"apiKey": "FIXTURE-WEB-KEY", "authDomain": "p-proj1.firebaseapp.com", "appId": "1:123456:web:abcdef",
       "projectId": "p-proj1"}


def _directives(policy):
    return {d.split(" ", 1)[0]: d.split(" ", 1)[1] if " " in d else "" for d in policy.split("; ")}


@pytest.fixture
def google_env(env, monkeypatch):
    app, admin, csrf = env
    import smsgw.api.web as web
    r = admin.put("/api/v1/admin/auth", headers=csrf, json={"firebase_enabled": True, "project_id": "p-proj1",
                                                              "web_config": CFG})
    assert r.status_code == 200
    monkeypatch.setattr(web, "firebase_sdk_available", lambda: True)
    return env


def test_documented_policies_equal_what_the_app_sends(env, google_env):
    from smsgw.web import csp_docs
    app, admin, _ = env
    strict = app.test_client().get("/signup")                     # any page without Google
    assert csp_docs.strict_policy() == strict.headers["Content-Security-Policy"]
    sent = app.test_client().get("/login").headers["Content-Security-Policy"]
    assert csp_docs.login_policy_with_google("p-proj1.firebaseapp.com") == sent
    assert csp_docs.login_policy_with_google() == sent.replace("p-proj1.firebaseapp.com", "<authDomain>")


def test_override_differs_from_the_apps_policy_only_in_script_src(google_env):
    from smsgw.web import csp_docs
    app = google_env[0]
    sent = _directives(app.test_client().get("/login").headers["Content-Security-Policy"])
    ov = _directives(csp_docs.override_policy("p-proj1.firebaseapp.com"))
    assert set(sent) == set(ov)
    assert [k for k in sent if sent[k] != ov[k]] == ["script-src"]
    assert ov["script-src"] == "'self' https://apis.google.com"
    assert ov["frame-ancestors"] == "'none'" and ov["default-src"] == "'self'" and ov["style-src"] == "'self'"
    assert ov["img-src"] == "'self' data:"
    assert ov["frame-src"].startswith("https://p-proj1.firebaseapp.com")
    for h in ("identitytoolkit.googleapis.com", "securetoken.googleapis.com", "www.googleapis.com"):
        assert f"https://{h}" in ov["connect-src"]


def test_login_still_sends_the_strict_policy_the_code_has_always_sent(env):
    app = env[0]
    got = app.test_client().get("/login").headers["Content-Security-Policy"]
    assert got == "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    assert "apis.google.com" not in got and got.count("script-src") == 1
    # one header only
    assert len(app.test_client().get("/login").headers.getlist("Content-Security-Policy")) == 1


def test_login_with_google_keeps_script_src_self_and_one_header(google_env):
    app = google_env[0]
    r = app.test_client().get("/login")
    assert len(r.headers.getlist("Content-Security-Policy")) == 1
    assert _directives(r.headers["Content-Security-Policy"])["script-src"] == "'self'"


def test_web_py_csp_source_is_untouched():
    src = (ROOT / "server" / "smsgw" / "api" / "web.py").read_text()
    assert "apis.google.com" not in src
    assert "CSP_BASE = \"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:\"" in src


def _auth(env):
    return env[1].get("/admin/auth").get_data(as_text=True)


def _unescape(html):
    import html as h
    return h.unescape(html)


def test_auth_page_step5_offers_three_alternatives_with_recommendations(env):
    from smsgw.web import csp_docs
    page = _unescape(_auth(env))
    i = page.index('id="step-5"')
    step = page[i:page.index("</section>", i)]
    # the picker table is at the top of the step
    assert step.index('id="csp-picker"') < step.index('id="alt-local"') < step.index('id="alt-proxy"') < step.index('id="alt-localhost"')
    assert step.count("Recommended when") == 3
    for needle in ("Local sign-in only", "Allow Google on the login page via your reverse proxy", "Try it on your own machine",
                   "Which alternative should I pick?", "Refused to load the script 'https://apis.google.com/js/api.js'",
                   "proxy_hide_header Content-Security-Policy;", "add_header Content-Security-Policy", "always;",
                   "location = /login", "header_down Content-Security-Policy", "caddy reverse-proxy",
                   "--header-down", "Browsers enforce", "intersection",
                   "Local login still works", "docker run", "localhost"):
        assert needle in step, needle
    assert csp_docs.strict_policy() in step
    assert csp_docs.login_policy_with_google() in step
    assert csp_docs.override_policy() in step
    assert "header_down -Content-Security-Policy" not in step      # in Caddy a delete after a set removes the header
    assert "Google changes console wording" in page
    assert "open decision" not in step.lower()


def test_auth_page_uses_the_saved_auth_domain_in_the_printed_policies(google_env):
    app, admin, _ = google_env
    from smsgw.web import csp_docs
    page = _unescape(admin.get("/admin/auth").get_data(as_text=True))
    assert csp_docs.override_policy("p-proj1.firebaseapp.com") in page
    assert "<authDomain>" not in page[page.index('id="step-5"'):page.index('id="done-csp"')]


def test_auth_page_step5_has_no_inline_style_or_script(env):
    page = _auth(env)
    assert " style=" not in page and not re.search(r"<script(?![^>]*\bsrc=)", page)


def _self_hosting():
    return (ROOT / "docs" / "self-hosting.md").read_text()


def test_self_hosting_prints_exactly_the_generated_policies_and_snippets():
    from smsgw.web import csp_docs
    sh = _self_hosting()
    assert csp_docs.strict_policy() in sh
    assert csp_docs.login_policy_with_google() in sh
    assert csp_docs.override_policy() in sh
    for needle in ("Recommended when", "proxy_hide_header Content-Security-Policy;", "location = /login",
                   "header_down Content-Security-Policy", "caddy reverse-proxy", "intersection",
                   "Refused to load the script 'https://apis.google.com/js/api.js'", "auth/unauthorized-domain",
                   "Which alternative should I pick?"):
        assert needle in sh, needle
    assert "header_down -Content-Security-Policy" not in sh
    assert "open decision" not in sh.lower() or "Login-page security policy (open decision)" not in sh


def test_snippets_in_docs_carry_the_override_with_the_auth_domain_placeholder():
    from smsgw.web import csp_docs
    sh = _self_hosting()
    ov = csp_docs.override_policy()
    nginx = next(b for b in re.findall(r"```nginx\n(.*?)```", sh, re.S) if "location = /login" in b and "ssl_certificate" not in b)      # the step-5 excerpt (the full config is tested in test_proxy_configs.py)
    caddy = next(b for b in re.findall(r"```caddyfile\n(.*?)```", sh, re.S) if "handle /login" in b and "example.org" in b)
    assert f'add_header Content-Security-Policy "{ov}" always;' in nginx
    assert nginx.index("location = /login") < nginx.index("proxy_hide_header Content-Security-Policy;") < nginx.index("add_header")
    assert f'header_down Content-Security-Policy "{ov}"' in caddy
    assert "handle /login" in caddy
    local = re.search(r"```sh\n\s*(docker run [^\n]*caddy reverse-proxy[^\n]*)\n\s*```", sh)
    assert local and f'--header-down "Content-Security-Policy: {ov}"' in local.group(1)
