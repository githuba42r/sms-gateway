"""The 'Login security setup' instructions: /admin/auth carries the steps and forms, /admin/firebase-guide the error
table; no duplicated step lists, console links are safe, nothing claims the Google popup works under the strict CSP."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _auth(env):
    _, c, _ = env
    return c.get("/admin/auth").get_data(as_text=True)


def _guide(env):
    _, c, _ = env
    return c.get("/admin/firebase-guide").get_data(as_text=True)


def test_auth_page_has_five_ordered_steps_each_with_a_done_line(env):
    html = _auth(env)
    ids = [f'id="step-{i}"' for i in range(1, 6)]
    pos = [html.index(i) for i in ids]
    assert pos == sorted(pos)
    assert html.count('class="card step wizard-panel"') == 5
    assert html.count('class="done-when"') >= 5
    for did in ("done-local", "done-totp", "done-signup", "done-gconfig", "done-genabled", "done-glogin", "done-csp"):
        assert f'id="{did}"' in html, did
    assert html.count("You're done when") >= 7
    for h in ("Local sign-in", "Two-factor", "Signup policy", "Google sign-in via Firebase Authentication", "Login-page policy"):
        assert h in html, h
    assert 'id="auth-overall"' in html


def test_auth_page_content_covers_the_requirements(env):
    html = _auth(env)
    for needle in (
            # 1 local
            "cannot be turned off", "python -m smsgw admin reset-password", "python -m smsgw admin enable",
            "python -m smsgw admin disable-totp", "docker compose exec smsgw",
            # 2 totp
            "/account/security", "10 recovery codes", "<strong>once</strong>", "emailed recovery link",
            "Secrets, codes and recovery codes are never shown",
            # 3 signup
            "requires administrator approval" if False else "need administrator approval", "copy the one-time link", "Create the invitation",
            # 4 google
            "Get started", "Sign-in method", "project support email", "Your apps", "firebaseConfig", "Authorized domains",
            "auth/unauthorized-domain", "Which key is which", "current_key", "same Firebase project", "messagingSenderId",
            "never links automatically to an existing active local account", "verified email",
            "Sign in with Google", "Firebase authentication",
            # 5 csp
            "https://apis.google.com", "Refused to load the script", "Recommended when", "Which alternative should I pick?",
            # wording caveat
            "Google changes console wording"):
        assert needle in html, needle
    assert "<code>&lt;/&gt;</code>" in html


def test_auth_page_does_not_claim_google_popup_works(env):
    html = _auth(env)
    assert "will work" not in html and "works under" not in html
    assert "never loosens" in html


def test_console_links_are_new_tab_noopener_and_generic_until_a_project_is_saved(env):
    html = _auth(env)
    anchors = re.findall(r'<a [^>]*href="https://console\.firebase\.google\.com[^"]*"[^>]*>', html)
    assert len(anchors) >= 4
    for a in anchors:
        assert 'target="_blank"' in a and 'rel="noopener noreferrer"' in a, a
    for i in ("lnk-providers", "lnk-general", "lnk-domains"):
        assert f'id="{i}"' in html and "/project/_/" in re.search(rf'<a id="{i}" href="([^"]+)"', html).group(1)


def test_server_host_is_rendered_from_public_url_only(env):
    html = _auth(env)
    assert 'data-server-host="sms.example.com"' in html
    assert 'id="server-host"' in html


def test_authsteps_is_loaded_and_no_inline_script(env):
    html = _auth(env)
    assert "authsteps.js" in html and html.index("authsteps.js") < html.index("admin_auth.js")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)


def test_guide_links_to_the_steps_and_holds_the_error_table_without_a_step_list(env):
    g = _guide(env)
    assert 'href="/admin/auth#step-4"' in g and 'href="/admin/auth"' in g
    assert 'id="login-security"' in g and 'id="login-errors"' in g
    assert "<ol" not in g
    for needle in ("auth/unauthorized-domain", "auth/operation-not-allowed", "auth/popup-blocked", "auth/invalid-api-key",
                   "project mismatch", "Refused to load the script", "No &ldquo;Sign in with Google&rdquo; button",
                   "vendor_firebase.sh", "signup_disabled", "Two-factor code rejected", "Locked out", "admin enable"):
        assert needle in g, needle
    # the old inline paragraph about Google sign-in is gone: the steps live on the Authentication page only
    assert "register a <strong>Web</strong> app" not in g and "Add this server's host under" not in g
    a = _auth(env)
    assert "Generate new private key" not in a
    assert 'class="steps"' not in g


def test_login_page_policy_is_unchanged_and_strict_by_default(env):
    app, _, _ = env
    r = app.test_client().get("/login")
    assert "apis.google.com" not in r.headers["Content-Security-Policy"]


def test_no_real_project_values_anywhere_in_the_repo():
    needles = ["AIzaSyAf8" + "hlr", "135fd01c19c6" + "fc6c2b3590", "fcmsmsgateway" + "-a6338", "4225231" + "5057"]
    key_pattern = re.compile(r"AIza[0-9A-Za-z_-]{35}")      # what secret scanners look for in a Google API key
    skip = {".git", ".venv", "node_modules", "__pycache__", "data-dev", "egg-info"}
    for p in ROOT.rglob("*"):
        if not p.is_file() or any(s in p.parts or s in str(p) for s in skip) or p.suffix in (".png", ".jpg", ".pyc", ".apk"):
            continue
        if "/.superpowers/" in str(p) or p.stat().st_size > 2_000_000:
            continue
        try:
            t = p.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        for n in needles:
            assert n not in t, f"{p} contains a real project value"
        assert not key_pattern.search(t), f"{p} contains something shaped like a Google API key"


def test_docs_mirror_the_in_app_instructions_and_record_the_open_decision():
    sh = (ROOT / "docs" / "self-hosting.md").read_text()
    for needle in ("Login security setup", "admin enable <username>", "admin reset-password", "admin disable-totp",
                   "Get started", "Sign-in method", "Authorized domains", "auth/unauthorized-domain", "current_key",
                   "10 recovery codes", "copy the one-time link", "https://apis.google.com/js/api.js",
                   "Which alternative should I pick?", "IDENTITY_PROVIDER=firebase", "firebase_web_config", "vendor_firebase.sh --check",
                   "/admin/firebase-guide#login-security"):
        assert needle in sh, needle
    acc = (ROOT / "docs" / "acceptance-phase1.md").read_text()
    for needle in ("literal browser walkthrough", "Authorized domains", "Sign in with Google", "auth/invalid-api-key",
                   "auth/unauthorized-domain", "auth/operation-not-allowed", "Refused to load the script",
                   "admin enable", "cannot_modify_self", "vendor_firebase.sh --check", "Alternative 2", "Alternative 3",
                   "two Content-Security-Policy"):
        assert needle in acc, needle


def test_login_csp_was_not_loosened_for_apis_google_com():
    src = (Path(__file__).resolve().parents[2] / "smsgw" / "api" / "web.py").read_text()
    assert "apis.google.com" not in src
