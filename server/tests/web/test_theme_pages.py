"""Task 33: the theme toggle is in the top bar of every page; the no-flash script is external and synchronous."""
import json
import re
import subprocess
from pathlib import Path

import pytest

from e2e_helpers import make_app
from jobs.conftest import Clock

WEB = Path(__file__).resolve().parents[2] / "smsgw" / "web"
PAGES = ["/", "/devices", "/account/security", "/admin/users", "/admin/settings", "/admin/fcm", "/admin/auth"]


def _theme_js_colors():
    """theme.js is the single source of the meta colours: read its COLORS through node, never a literal copy here."""
    out = subprocess.run(["node", "-e", "console.log(JSON.stringify(require(process.argv[1]).COLORS))",
                          str(WEB / "static" / "theme.js")], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _check_head(html):
    head = html.split("</head>")[0]
    m = re.search(r'<script src="[^"]*theme-init\.js[^"]*"></script>', head)
    assert m, "theme-init.js must be a plain external script in <head>"
    assert "defer" not in m.group(0) and "async" not in m.group(0) and "module" not in m.group(0)
    assert head.index("theme-init.js") < head.index("app.css"), "the no-flash script must run before the stylesheet paints"
    assert '<meta name="color-scheme" content="light dark">' in head
    # two theme-color metas, one per prefers-color-scheme (Task 35); theme.js rewrites both when the user overrides
    colors = _theme_js_colors()
    assert f'<meta name="theme-color" content="{colors["light"]}" media="(prefers-color-scheme: light)">' in head
    assert f'<meta name="theme-color" content="{colors["dark"]}" media="(prefers-color-scheme: dark)">' in head


def _check_toggle(html):
    m = re.search(r'<button[^>]*id="theme-toggle"[^>]*>', html)
    assert m, "theme toggle missing"
    tag = m.group(0)
    label = "Theme: system \u2014 switch to light"
    assert f'aria-label="{label}"' in tag and f'title="{label}"' in tag and f'data-tip="{label}"' in tag
    assert re.search(r"\shidden[\s>]", tag), "rendered hidden: theme.js un-hides it (no JavaScript, no toggle)"
    assert 'id="theme-status"' in html and 'aria-live="polite"' in html
    assert re.search(r'id="theme-toggle".*?<use href="#i-monitor"/>', html, re.S)
    assert "theme.js" in html


def test_toggle_on_public_pages(env):
    c = env[0].test_client()
    for path in ("/login", "/signup", "/invite/" + "A" * 43, "/totp/recover/" + "A" * 43, "/verify-email/" + "A" * 43,
                 "/password-reset/" + "A" * 43):
        html = c.get(path).get_data(as_text=True)
        _check_head(html); _check_toggle(html)


def test_toggle_on_setup_page(tmp_path):
    app, _, _ = make_app(tmp_path, Clock(), settings={})   # no administrator yet: /setup renders
    html = app.test_client().get("/setup").get_data(as_text=True)
    _check_head(html); _check_toggle(html)


def test_toggle_on_authenticated_pages(env, user_client):
    app, admin, _ = env
    uc, _ = user_client
    for c, paths in ((admin, [p for p in PAGES if p.startswith("/admin")] + ["/account/security"]), (uc, ["/", "/devices", "/tokens", "/webhooks"])):
        for p in paths:
            html = c.get(p).get_data(as_text=True)
            _check_head(html); _check_toggle(html)


PRE_TASK_CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'"


def test_static_theme_scripts_are_served(env):
    _, admin, _ = env
    for f in ("theme-init.js", "theme.js", "icons.js"):
        r = admin.get(f"/static/{f}")
        assert r.status_code == 200, f


def test_csp_header_is_the_pre_task_policy_on_login_and_signup(env):
    c = env[0].test_client()
    for path in ("/login", "/signup"):
        r = c.get(path)
        assert r.headers["Content-Security-Policy"] == PRE_TASK_CSP, path


def test_sprite_matches_icons_js_names():
    sprite = set(re.findall(r'<symbol id="i-([a-z-]+)"', (WEB / "templates" / "_icons.html").read_text()))
    out = subprocess.run(["node", "-e", f"console.log(JSON.stringify(require('{WEB}/static/icons.js').ICON_NAMES))"], capture_output=True, text=True, check=True).stdout
    assert set(json.loads(out)) == sprite


def _run_init(storage_js):
    js = f"""
const vm = require('vm'); const fs = require('fs');
const attrs = {{}};
const ctx = {{ document: {{ documentElement: {{ setAttribute(k, v) {{ attrs[k] = v; }} }} }}, window: {{ {storage_js} }} }};
vm.runInNewContext(fs.readFileSync('{WEB}/static/theme-init.js', 'utf8'), ctx);
console.log(JSON.stringify(attrs));
"""
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


def test_theme_init_applies_saved_choice_and_ignores_everything_else():
    assert _run_init("localStorage: { getItem: () => 'dark' }") == {"data-theme": "dark"}
    assert _run_init("localStorage: { getItem: () => 'light' }") == {"data-theme": "light"}
    assert _run_init("localStorage: { getItem: () => 'system' }") == {}
    assert _run_init("localStorage: { getItem: () => '\"><script>' }") == {}
    assert _run_init("localStorage: { getItem() { throw new Error('denied'); } }") == {}
    assert _run_init("get localStorage() { throw new Error('blocked'); }") == {}
