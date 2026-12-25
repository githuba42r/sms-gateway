"""The 'Login security setup' instructions: /admin/auth carries the steps and forms, /admin/firebase-guide the error
table; no duplicated step lists, console links are safe, nothing claims the Google popup works under the strict CSP."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _auth(env):
    _, c, _ = env
    return c.get("/admin/auth").get_data(as_text=True)


def _guide(env):
    _, c, _ = env
    return c.get("/admin/firebase-guide").get_data(as_text=True)


def test_auth_page_has_six_ordered_steps_each_with_a_done_line(env):
    html = _auth(env)
    ids = [f'id="step-{i}"' for i in range(1, 7)]
    pos = [html.index(i) for i in ids]
    assert pos == sorted(pos)
    assert html.count('class="card step wizard-panel"') == 6        # step 6: phone sign-in
    assert html.count('class="done-when"') >= 6
    for did in ("done-local", "done-totp", "done-signup", "done-gconfig", "done-genabled", "done-glogin", "done-csp",
                "done-phone"):
        assert f'id="{did}"' in html, did
    assert html.count("You're done when") >= 7
    for h in ("Local sign-in", "Two-factor", "Signup policy", "Google sign-in via Firebase Authentication", "Login-page policy",
              "Phone sign-in"):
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


_NEEDLES = ["AIzaSyAf8" + "hlr", "135fd01c19c6" + "fc6c2b3590", "fcmsmsgateway" + "-a6338", "4225231" + "5057"]
_KEY_PATTERN = re.compile(r"AIza[0-9A-Za-z_-]{35}")      # what secret scanners look for in a Google API key
_SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", "data-dev", "egg-info"}
_SKIP_SUFFIXES = (".png", ".jpg", ".pyc", ".apk", ".jar", ".keystore")


def _select_scannable(ls_files_output: bytes) -> list[str]:
    """Turn `git ls-files -z` output into the relative paths worth scanning (tracked files only)."""
    out = []
    for rel in ls_files_output.decode("utf-8", "surrogateescape").split("\0"):
        if not rel:
            continue
        p = Path(rel)
        if any(s in p.parts or s in rel for s in _SKIP_DIRS) or p.suffix in _SKIP_SUFFIXES or "/.superpowers/" in "/" + rel:
            continue
        out.append(rel)
    return out


def _tracked_files(root: Path) -> bytes:
    try:
        r = subprocess.run(["git", "ls-files", "-z", "--cached"], cwd=root, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        pytest.skip(f"git is unavailable or {root} is not a git work tree: {e}")
    return r.stdout


def _find_real_project_values(root: Path, rels: list[str]) -> list[str]:
    """Return a problem description per file in `rels` (relative to root) holding a real project value."""
    problems = []
    for rel in rels:
        p = root / rel
        try:
            if not p.is_file() or p.stat().st_size > 2_000_000:
                continue
            t = p.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        if any(n in t for n in _NEEDLES):
            problems.append(f"{rel} contains a real project value")
        if _KEY_PATTERN.search(t):
            problems.append(f"{rel} contains something shaped like a Google API key")
    return problems


def test_no_real_project_values_anywhere_in_the_repo():
    """Tracked (and staged) files only: gitignored local files may legitimately hold public Firebase ids."""
    problems = _find_real_project_values(ROOT, _select_scannable(_tracked_files(ROOT)))
    assert not problems, problems


def test_file_selection_uses_the_tracked_list_and_drops_binary_and_vendored_paths():
    out = b"server/a.py\0docs/x.md\0img/a.png\0server/.venv/lib/x.py\0server/data-dev/y.json\0app/k.keystore\0lib/z.jar\0"
    assert _select_scannable(out) == ["server/a.py", "docs/x.md"]
    # an ignored local file is simply absent from `git ls-files`, so it is never selected
    assert "android/local-dev-pairing.json" not in _select_scannable(out)


def test_scan_catches_a_tracked_file_containing_a_needle(tmp_path):
    (tmp_path / "ok.txt").write_text("nothing here")
    (tmp_path / "bad.txt").write_text("id " + _NEEDLES[2])
    (tmp_path / "key.txt").write_text("AIza" + "x" * 35)
    (tmp_path / "ignored.txt").write_text(_NEEDLES[0])     # not in the file list: must not be reported
    found = _find_real_project_values(tmp_path, ["ok.txt", "bad.txt", "key.txt"])
    assert found == ["bad.txt contains a real project value", "key.txt contains something shaped like a Google API key"]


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
