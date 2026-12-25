"""Task 28: the FULL nginx and Caddy configs (one source: smsgw/web/snippets/*), their tab page on /admin/auth and the
copy in docs/self-hosting.md. Config text is parsed, not run, here; tests/web/test_csp_proxy_docker.py runs them."""
import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
STATIC = ROOT / "server" / "smsgw" / "web" / "static"
CFG = {"apiKey": "FIXTURE-WEB-KEY", "authDomain": "p-proj1.firebaseapp.com", "appId": "1:123456:web:abcdef",
       "projectId": "p-proj1"}
FORBIDDEN = ("AIzaSyAf8" + "hlr", "135fd01c19c6" + "fc6c2b3590", "fcmsmsgateway" + "-a6338", "4225231" + "5057")


def _strip_comments(text, prefix="#"):
    out = []
    for line in text.splitlines():
        in_q, cut = False, None
        for i, ch in enumerate(line):
            if ch == '"':
                in_q = not in_q
            elif ch == prefix and not in_q:
                cut = i
                break
        out.append(line if cut is None else line[:cut])
    return "\n".join(out)


def _balanced(code):
    depth = 0
    for ch in re.sub(r'"[^"\n]*"', '""', code):
        depth += (ch == "{") - (ch == "}")
        assert depth >= 0
    return depth == 0


@pytest.fixture
def docs():
    from smsgw.web import proxy_docs
    return proxy_docs


def test_nginx_full_has_every_required_piece(docs):
    from smsgw.web import csp_docs
    text = docs.nginx_full()
    code = _strip_comments(text)
    assert _balanced(code)
    for needle in ("listen 80;", "return 301 https://$host$request_uri;", "listen 443 ssl http2;", "listen [::]:443 ssl http2;",
                   "ssl_certificate     /etc/letsencrypt/live/sms.example.com/fullchain.pem;",
                   "ssl_certificate_key /etc/letsencrypt/live/sms.example.com/privkey.pem;",
                   "ssl_protocols       TLSv1.2 TLSv1.3;", "location = /login {", "location / {",
                   "proxy_pass http://127.0.0.1:8080;", "proxy_set_header Host              $host;",
                   "proxy_set_header X-Real-IP         $remote_addr;", "proxy_set_header X-Forwarded-Proto $scheme;",
                   "proxy_http_version 1.1;", "proxy_read_timeout 60s;", "client_max_body_size 1m;",
                   "proxy_hide_header Content-Security-Policy;", "map $request_uri $smsgw_loggable",
                   "if=$smsgw_loggable;", "~^/invite/", "~^/verify-email/", "~^/totp/recover/"):
        assert needle in code, needle
    assert code.count("access_log ") == 2 and code.count("if=$smsgw_loggable") == 2     # port 80 AND 443
    assert "TRUST_PROXY=true" in text and "PUBLIC_URL=https://sms.example.com" in text and "WHAT TO CHANGE" in text
    assert "X-Forwarded-For   $remote_addr;" in code and "$proxy_add_x_forwarded_for" not in code
    # HSTS is optional (commented) in the server block AND repeated, commented, inside the /login location
    assert text.count("#add_header Strict-Transport-Security") == 2 and "Strict-Transport-Security" not in code
    # exactly one live CSP add_header, inside location = /login, after the hide
    start = code.index("location = /login")
    login = code[start:code.index("location / {", start)]
    assert code.count("add_header Content-Security-Policy") == 1 and "add_header Content-Security-Policy" in login
    assert login.index("proxy_hide_header Content-Security-Policy;") < login.index("add_header Content-Security-Policy")
    assert f'add_header Content-Security-Policy "{csp_docs.override_policy()}" always;' in login
    # the /login location repeats the proxy lines (it is a separate location)
    for needle in ("proxy_pass http://127.0.0.1:8080;", "proxy_set_header Host", "proxy_set_header X-Forwarded-Proto $scheme;"):
        assert needle in login, needle


def test_caddy_full_has_every_required_piece(docs):
    from smsgw.web import csp_docs
    text = docs.caddy_full()
    code = _strip_comments(text)
    assert _balanced(code)
    for needle in ("sms.example.com {", "reverse_proxy 127.0.0.1:8080", "handle /login {", "handle {",
                   "@tokens path /invite/* /verify-email/* /totp/recover/*", "log_skip @tokens", "max_size 1MiB"):
        assert needle in code, needle
    assert f'header_down Content-Security-Policy "{csp_docs.override_policy()}"' in code
    assert code.count("header_down") == 1 and "header_down -" not in text.replace("header_down whose", "")
    assert "TRUST_PROXY=true" in text and "WHAT TO CHANGE" in text


def _nginx_location(code, head):
    start = code.index(head)
    return code[start:code.index("}", start)]


def test_nginx_full_raises_the_body_cap_on_exactly_the_upload_routes(docs):
    """Task 66 (M3): 1m everywhere, 3m for MMS attachments, 9m for the phone's message upload and MMS parts (the app's
    default caps 2 MiB / 8 MiB / 8 MiB plus a margin), each block a full proxy location; no CSP line in them."""
    import re as _re
    code = _strip_comments(docs.nginx_full())
    assert code.count("client_max_body_size") == 3
    att = _nginx_location(code, "location = /api/v1/attachments {")
    dev = _nginx_location(code, "location ~ ^/api/v1/device/messages(/[^/]+/parts/[0-9]+)?$ {")
    assert "client_max_body_size 3m;" in att and "client_max_body_size 9m;" in dev
    for block in (att, dev):
        for needle in ("proxy_pass http://127.0.0.1:8080;", "proxy_http_version 1.1;", "proxy_set_header Host              $host;",
                       "proxy_set_header X-Forwarded-For   $remote_addr;", "proxy_set_header X-Forwarded-Proto $scheme;"):
            assert needle in block, needle
        assert "Content-Security-Policy" not in block and "add_header" not in block
    rx = _re.compile(r"^/api/v1/device/messages(/[^/]+/parts/[0-9]+)?$")
    assert rx.match("/api/v1/device/messages") and rx.match("/api/v1/device/messages/abc123/parts/0")
    assert not rx.match("/api/v1/device/messages/abc/parts/0/x") and not rx.match("/api/v1/device/messages/sync")


def test_caddy_full_raises_the_body_cap_on_exactly_the_upload_routes(docs):
    code = _strip_comments(docs.caddy_full())
    assert "the largest thing the app accepts is a small json document" not in docs.caddy_full().lower()
    rx = "^/api/v1/device/messages(/[^/]+/parts/[0-9]+)?$"
    for needle in ("@attachment_upload path /api/v1/attachments", f"@device_upload path_regexp {rx}",
                   "not path /api/v1/attachments", f"not path_regexp {rx}",
                   "request_body @ordinary_body {\n\t\tmax_size 1MiB", "request_body @attachment_upload {\n\t\tmax_size 3MiB",
                   "request_body @device_upload {\n\t\tmax_size 9MiB"):
        assert needle in code, needle
    assert code.count("request_body") == 3 and code.count("max_size") == 3


def test_policy_is_substituted_from_the_one_function_never_hand_copied(docs):
    from smsgw.web import csp_docs
    for name in ("nginx-full.conf", "Caddyfile-full"):
        raw = (ROOT / "server" / "smsgw" / "web" / "snippets" / name).read_text()
        assert raw.count(docs.MARKER) == 1 and "script-src 'self'" not in raw
    assert docs.nginx_full("p-proj1.firebaseapp.com").count(csp_docs.override_policy("p-proj1.firebaseapp.com")) == 1
    assert docs.caddy_full("p-proj1.firebaseapp.com").count(csp_docs.override_policy("p-proj1.firebaseapp.com")) == 1
    assert docs.MARKER not in docs.nginx_full() + docs.caddy_full()


def test_no_unmarked_placeholders_and_no_real_identifiers(docs):
    for text in (docs.nginx_full(), docs.caddy_full()):
        assert set(re.findall(r"<[A-Za-z][A-Za-z0-9]*>", text)) <= {"<authDomain>"}
        assert not re.search(r"AIza[0-9A-Za-z_-]{35}", text)
        for bad in FORBIDDEN:
            assert bad not in text
        # every line that holds the example host in a directive a first-time admin must change says CHANGE
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.lstrip().startswith("#"):
                continue
            if re.search(r"^\s*(server_name|ssl_certificate|ssl_certificate_key)\b", line) or line.startswith("sms.example.com {"):
                assert "CHANGE" in line or "CHANGE" in lines[i - 1], line
        assert "BEGIN" not in text and "PRIVATE KEY" not in text


def _unescape(h):
    return html.unescape(h)


def test_auth_page_tabs_markup(env):
    from smsgw.web import proxy_docs
    page = env[1].get("/admin/auth").get_data(as_text=True)
    text = _unescape(page)
    i = text.index('id="alt-proxy"')
    sec = text[i:text.index('id="alt-localhost"')]
    ids = re.findall(r'<div class="proxy-panel" id="(alt-proxy-[a-z]+)" data-tab="([a-z]+)" data-label="([^"]+)"', sec)
    assert [x[0] for x in ids] == ["alt-proxy-nginx", "alt-proxy-caddy", "alt-proxy-local", "alt-proxy-header"]
    assert [x[2] for x in ids] == ["nginx", "Caddy", "Local test proxy", "Header-only reference"]
    # no-JS view: every panel has its own heading and none is hidden in the markup
    for pid, _, _ in ids:
        panel = sec[sec.index(f'id="{pid}"'):]
        assert re.match(r'[^>]*>\s*<h4>', panel)
        assert "hidden" not in panel[:panel.index(">")]
    assert proxy_docs.nginx_full() in sec and proxy_docs.caddy_full() in sec
    for needle in ("proxy_pass http://127.0.0.1:8080;", "TRUST_PROXY=true", "caddy:2-alpine caddy reverse-proxy",
                   "Traefik", "exactly one", "Content-Security-Policy"):
        assert needle in sec, needle
    assert 'id="proxy-tabs"' in sec and "proxytabs.js" in page and "admin_proxytabs.js" in page
    assert " style=" not in page and not re.search(r"<script(?![^>]*\bsrc=)", page)
    assert page.count('id="alt-proxy"') == 1 and 'id="alt-localhost"' in page      # alternative 3 stays findable


def test_auth_page_prints_the_saved_auth_domain_in_the_configs(env):
    from smsgw.web import proxy_docs
    app, admin, csrf = env
    assert admin.put("/api/v1/admin/auth", headers=csrf, json={"firebase_enabled": True, "project_id": "p-proj1",
                                                                 "web_config": CFG}).status_code == 200
    text = _unescape(admin.get("/admin/auth").get_data(as_text=True))
    assert proxy_docs.nginx_full("p-proj1.firebaseapp.com") in text
    assert proxy_docs.caddy_full("p-proj1.firebaseapp.com") in text


def test_js_tab_ids_match_the_template():
    js = (STATIC / "proxytabs.js").read_text()
    tpl = (ROOT / "server" / "smsgw" / "web" / "templates" / "_proxy_tabs.html").read_text()
    js_ids = re.findall(r'\{ id: "([a-z]+)", label: "([^"]+)" \}', js)
    tpl_ids = re.findall(r'id="alt-proxy-([a-z]+)" data-tab="[a-z]+" data-label="([^"]+)"', tpl)
    assert js_ids == tpl_ids and len(js_ids) == 4


def test_ui_scripts_are_progressive_and_clipboard_guarded():
    ui = (STATIC / "admin_proxytabs.js").read_text()
    # Task 33: tab buttons are built by SG.tabButton (the only non-icon button), still with role=tab
    assert 'setAttribute("role", "tablist")' in ui and 'role: "tab"' in ui and 'setAttribute("role", "tabpanel")' in ui
    assert "aria-selected" in ui and "aria-controls" in ui and "history.replaceState" in ui and "hashchange" in ui
    cp = (STATIC / "admin_copy.js").read_text() + (STATIC / "copyblock.js").read_text()
    for src in (ui, cp):
        assert "innerHTML" not in src and "localStorage" not in src and "eval(" not in src
    assert "execCommand" in cp and "env.clipboard" in cp and "MANUAL_MESSAGE" in cp and "btn.hidden = false" in cp


COPY_IDS = {"nginx": "conf-nginx", "caddy": "conf-caddy", "local": "conf-local",
            "strict": "conf-strict", "google": "conf-google", "override": "conf-override", "check": "conf-check",
            "localhost": "conf-localhost"}


def test_every_example_block_has_a_copy_control_with_stable_ids(env):
    page = env[1].get("/admin/auth").get_data(as_text=True)
    for name, block in COPY_IDS.items():
        assert page.count(f'id="{block}"') == 1, block
        # Task 33: an icon button named "Copy <what>" (aria-label/title/tooltip), hidden until JS runs
        m = re.search(rf'<button type="button" id="copy-{name}" class="icon-btn kind-subtle copy-btn" aria-label="Copy ([^"]+)" '
                      rf'title="Copy \1" data-tip="Copy \1" data-copy-target="{block}" data-copy-label="\1" hidden>', page)
        assert m, name
        assert f'id="copy-{name}-hint"' in page and re.search(rf'id="copy-{name}-msg" role="status" aria-live="polite"', page)
        assert page.index(f'id="copy-{name}"') < page.index(f'id="{block}"')   # the control sits above its block
    assert "copyblock.js" in page and "admin_copy.js" in page
    # the example blocks are plain visible <pre><code>, never inside <details>
    for m in re.finditer(r'<details class="more">(.*?)</details>', page, re.S):
        assert "<pre" not in m.group(1)


def test_copied_text_is_the_block_text_exactly_with_placeholders(env):
    from smsgw.web import proxy_docs
    text = html.unescape(env[1].get("/admin/auth").get_data(as_text=True))
    m = re.search(r'<pre class="snippet" id="conf-nginx" tabindex="0"><code>(.*?)</code></pre>', text, re.S)
    assert m and m.group(1) == proxy_docs.nginx_full()
    assert "sms.example.com" in m.group(1) and "<authDomain>" in m.group(1)
    m = re.search(r'<pre class="snippet" id="conf-caddy" tabindex="0"><code>(.*?)</code></pre>', text, re.S)
    assert m and m.group(1) == proxy_docs.caddy_full()


def test_touched_pages_are_clean(env):
    admin = env[1]
    for path in ("/admin/auth", "/admin/firebase-guide"):
        page = admin.get(path).get_data(as_text=True)
        assert " style=" not in page, path
        assert not re.search(r"<script(?![^>]*\bsrc=)", page), path
        assert not re.search(r"\son[a-z]+=", page), path
        assert 'target="_blank"' not in page or all("noopener" in t for t in re.findall(r"<a [^>]*target=\"_blank\"[^>]*>", page))


# ---- docs/self-hosting.md carries the identical text -----------------------------------------------------------------
def _sh():
    return (ROOT / "docs" / "self-hosting.md").read_text()


def test_self_hosting_contains_the_identical_full_configs(docs):
    sh = _sh()
    assert docs.nginx_full() in sh and docs.caddy_full() in sh
    assert "### Full nginx example" in sh and "### Full Caddyfile" in sh
    for bad in FORBIDDEN:
        assert bad not in sh


def test_acceptance_walkthrough_covers_the_tabs():
    acc = (ROOT / "docs" / "acceptance-phase1.md").read_text()
    for needle in ("#alt-proxy-nginx", "#alt-proxy-caddy", "#alt-proxy-local", "ArrowRight", "Home", "End",
                   "JavaScript disabled", "Copy nginx config", "Header-only reference", "paste"):
        assert needle in acc, needle
