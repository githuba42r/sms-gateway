"""Task 31: fixes from the opus review of Tasks 28-30 (proxy configs, docs excerpt, small page/CSS items)."""
import re
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[2]
ROOT = SERVER.parent
SNIP = SERVER / "smsgw" / "web" / "snippets"
STATIC = SERVER / "smsgw" / "web" / "static"
TPL = SERVER / "smsgw" / "web" / "templates"


def _code(text):
    return "\n".join(re.sub(r"(^|\s)#.*$", "", l) for l in text.splitlines())


def test_nginx_uses_the_portable_http2_listen_form():
    raw = (SNIP / "nginx-full.conf").read_text()
    code = _code(raw)
    assert "listen 443 ssl http2;" in code and "listen [::]:443 ssl http2;" in code
    assert not re.search(r"^\s*http2\s+on\s*;", code, re.M)         # `http2 on;` fails nginx -t before 1.25.1
    assert "1.25" in raw and "deprecat" in raw.lower()               # the comment explains why


def test_config_comment_lines_are_at_most_100_columns_except_the_policy_line():
    for name in ("nginx-full.conf", "Caddyfile-full"):
        for n, line in enumerate((SNIP / name).read_text().splitlines(), 1):
            if "@@CSP_OVERRIDE@@" in line:
                assert line.lstrip().startswith(("add_header", "header_down")), (name, n)
                continue
            assert len(line) <= 100, (name, n, len(line), line)


def test_policy_line_is_labelled_as_unwrappable():
    for name in ("nginx-full.conf", "Caddyfile-full"):
        lines = (SNIP / name).read_text().splitlines()
        i = next(i for i, l in enumerate(lines) if "@@CSP_OVERRIDE@@" in l)
        assert "one long line" in lines[i - 1].lower() and lines[i - 1].lstrip().startswith("#"), name


def test_nginx_checklist_lists_the_real_host_name_places_and_notes():
    raw = (SNIP / "nginx-full.conf").read_text()
    head = raw[:raw.index("map $request_uri")]
    assert "3 places" not in raw
    for needle in ("2 server_name", "2 certificate", "2 log"):
        assert needle in head, needle
    assert "ipv6" in raw.lower() and "listen [::]" in raw
    low = raw.lower()
    assert "error.log" in low and "upstream" in low


def test_caddy_mentions_the_older_log_skip_alternative():
    raw = (SNIP / "Caddyfile-full").read_text()
    assert "skip_log" in raw and "log_skip" in raw and "2.8" in raw


def test_excerpt_in_docs_carries_the_four_proxy_headers_everywhere():
    sh = (ROOT / "docs" / "self-hosting.md").read_text()
    blocks = [b for b in re.findall(r"```nginx\n(.*?)```", sh, re.S) if "location = /login" in b]
    assert len(blocks) >= 2
    for b in blocks:
        for n in ("proxy_http_version 1.1;", "X-Real-IP", "X-Forwarded-For   $remote_addr", "X-Forwarded-Proto $scheme"):
            assert n in re.sub(r"[ \t]+", " ", b) or n in b, n
        assert not re.search(r"^\s*http2\s+on\s*;", b, re.M)


def test_docs_nginx_never_says_http2_on_as_a_directive():
    sh = (ROOT / "docs" / "self-hosting.md").read_text()
    assert not re.search(r"^\s*http2\s+on\s*;", sh, re.M)


def test_proxy_docs_has_no_runtime_assert():
    src = (SERVER / "smsgw" / "web" / "proxy_docs.py").read_text()
    assert not re.search(r"^\s*assert\b", src, re.M)


def test_combined_put_losing_the_client_options_race_still_audits_the_stored_key(tmp_path, clock, monkeypatch):
    import json
    from test_tokens_and_fcm import GOOD_SA, OPTS, _no_file_env
    app, c, csrf = _no_file_env(tmp_path, clock)
    repo = app.extensions["smsgw"].repos.settings
    repo.set("fcm_client_options", json.dumps({"projectId": "half"}))          # incomplete: the PUT may replace it
    rival = json.dumps({**OPTS, "projectId": "rival"})
    real_get, fired = repo.get, []

    def racing_get(key):
        v = real_get(key)
        if key == "fcm_client_options" and not fired:
            fired.append(1)
            repo.set(key, rival)                      # another administrator saves between check and write
        return v
    monkeypatch.setattr(repo, "get", racing_get)
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    monkeypatch.undo()
    assert r.status_code == 409 and r.json["error"] == "already_configured"
    assert "key WAS saved" in r.json["detail"]
    assert repo.get("fcm_client_options") == rival
    assert repo.get("fcm_service_account")                                       # the key really is stored
    rows = c.get("/api/v1/admin/audit").json["entries"]
    upd = [x for x in rows if x["action"] == "settings.fcm.update"]
    assert len(upd) == 1 and "service_account" in upd[0]["detail"] and "client_options" not in upd[0]["detail"]


def test_wizard_focus_outline_is_only_suppressed_for_mouse_focus():
    css = (STATIC / "app.css").read_text()
    assert not re.search(r"\.wizard-heading:focus\s*\{", css)                 # it overrode the :focus-visible rule
    assert re.search(r"\.wizard-heading:focus-visible[^{]*\{[^}]*outline:\s*3px", css)
    assert re.search(r"\.wizard-heading:focus:not\(:focus-visible\)\s*\{\s*outline:\s*none", css)


def test_wizard_panels_use_their_own_attribute_not_the_indicator_one():
    wiz = (TPL / "_wizard.html").read_text()
    panel_line = next(l for l in wiz.splitlines() if 'class="card step wizard-panel"' in l)
    assert "data-wizard-setup-id" in panel_line and "data-setup-id" not in panel_line
    js = (STATIC / "admin_wizard.js").read_text()
    assert 'getAttribute("data-wizard-setup-id")' in js and 'getAttribute("data-setup-id")' not in js
    ind = (STATIC / "setup_indicators.js").read_text()
    assert 'querySelectorAll("[data-setup-id]")' in ind and "wizard-setup-id" not in ind


def test_rendered_wizard_pages_have_no_data_setup_id_on_panels(env):
    admin = env[1]
    for path in ("/admin/auth", "/admin/fcm", "/admin/email"):
        page = admin.get(path).get_data(as_text=True)
        for m in re.finditer(r'<section class="card step wizard-panel"[^>]*>', page):
            assert "data-setup-id" not in m.group(0), path


def test_proxy_tab_panels_are_not_an_extra_tab_stop():
    js = (STATIC / "admin_proxytabs.js").read_text()
    assert not re.search(r"\.tabIndex\s*=\s*0", js.replace("buttons[v.id].tabIndex = v.tabindex", ""))
    tpl = (TPL / "_proxy_tabs.html").read_text()
    assert tpl.count('<pre class="snippet"') == 5 and tpl.count('<pre class="snippet" id="conf-') == 5
    assert not re.search(r'class="proxy-panel"[^>]*tabindex', tpl)


def test_deep_link_scrolls_the_tab_bar_not_the_panel():
    js = (STATIC / "admin_proxytabs.js").read_text()
    assert "SGWizardScroll.toTabs(wrap)" in js
    assert "panels[p.tab]" not in js.split("function fromHash")[1].split("apply(T.initialTab")[0]


def test_wizard_deep_links_into_proxy_tabs_scroll_stepper_and_tab_bar_together():
    wiz = (STATIC / "admin_wizard.js").read_text()
    assert 'closest(".proxytabs")' in wiz and "SGWizardScroll.toTabs" in wiz and "W.scrollPlan" in wiz
    tabs = (STATIC / "admin_proxytabs.js").read_text()
    assert "SGWizardScroll.toTabs(wrap)" in tabs


def test_proxy_tabs_scroll_again_after_the_browsers_own_fragment_jump():
    js = (STATIC / "admin_proxytabs.js").read_text()
    assert 'addEventListener("load"' in js


def test_css_lets_long_values_and_tables_wrap_on_narrow_screens():
    css = (STATIC / "app.css").read_text()
    assert re.search(r"\bdd\s*\{[^}]*overflow-wrap:\s*anywhere", css)
    assert re.search(r"\.filetable td, \.filetable th\s*\{[^}]*overflow-wrap:\s*anywhere", css)


def _auth_html(env):
    return env[1].get("/admin/auth").get_data(as_text=True)


def test_step5_puts_the_tabs_first_and_the_policy_blocks_in_the_header_tab(env):
    page = _auth_html(env)
    i = page.index('id="alt-proxy"')
    sec = page[i:page.index('id="alt-localhost"')]
    assert sec.index('id="proxy-tabs"') < sec.index('id="conf-check"')
    assert "conf-google" not in sec[:sec.index('id="proxy-tabs"')] and "conf-override" not in sec[:sec.index('id="proxy-tabs"')]
    hdr = sec[sec.index('id="alt-proxy-header"'):]
    hdr = hdr[:hdr.index("</pre>", hdr.index('id="conf-override"'))]
    assert 'id="conf-google"' in hdr and 'id="conf-override"' in hdr
    assert 'id="conf-header"' not in page                       # one policy block, not two copies of the same string
    assert 'id="proxy-maintenance"' in page and page.index('id="proxy-maintenance"') > page.index('id="conf-check"')
    assert " style=" not in page


def test_current_state_sentence_is_above_the_wizard(env):
    page = _auth_html(env)
    assert page.index('id="auth-overall"') < page.index('data-wizard="auth"')
    assert page.count('id="auth-overall"') == 1 and "Current state:" in page


def test_step5_non_code_prose_is_short(env):
    import html as _h
    page = _auth_html(env)
    sec = re.search(r'<section class="card step wizard-panel" id="step-5".*?</section>', page, re.S).group(0)
    sec = re.sub(r"<details class=\"more\">.*?</details>", "", sec, flags=re.S)
    sec = re.sub(r"<pre\b.*?</pre>|<span class=\"muted copy-hint\".*?</span>", "", sec, flags=re.S)
    # Alternative 2 only is on screen: drop alternatives 1 and 3 and the three non-selected tab panels
    sec = re.sub(r'<div class="alt-choice" id="alt-(local|localhost)">.*?\n</div>', "", sec, flags=re.S)
    for t in ("caddy", "local", "header"):
        sec = re.sub(rf'<div class="proxy-panel" id="alt-proxy-{t}".*?\n</div>', "", sec, flags=re.S)
    words = len(_h.unescape(re.sub(r"<[^>]+>", " ", sec)).split())
    assert words <= 230, words
