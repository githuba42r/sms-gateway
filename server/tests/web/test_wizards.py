"""Task 30: the setup pages are wizards (one shared component). Template structure, the no-JS stacked fallback, the CSS rule
that nothing is hidden before the script runs, hub links into the wizards, the guide's table of contents."""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.I)
INLINE_STYLE = re.compile(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", re.I)

AUTH_TITLES = ["Local sign-in and resetting an administrator password", "Two-factor authentication and recovery",
               "Signup policy and invitations", "Google sign-in via Firebase Authentication", "Login-page policy",
               "Phone sign-in (approve on the registered phone)"]
FCM_TITLES = ["Client options (google-services.json)", "Service-account key", "Verify"]


class Tree(HTMLParser):
    """Just enough of a DOM: for each <section class="...wizard-panel..."> the tags (name, attrs) inside it."""

    def __init__(self):
        super().__init__()
        self.stack, self.panels, self.depth = [], [], 0
        self.all = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.all.append((tag, a))
        if tag == "section" and "wizard-panel" in (a.get("class") or ""):
            self.panels.append({"attrs": a, "tags": [], "text": []})
            self.stack.append(len(self.panels) - 1)
            self.depth = 1
            return
        if self.stack:
            if tag == "section":
                self.depth += 1
            self.panels[self.stack[-1]]["tags"].append((tag, a))

    def handle_endtag(self, tag):
        if self.stack and tag == "section":
            self.depth -= 1
            if self.depth == 0:
                self.stack.pop()

    def handle_data(self, data):
        if self.stack:
            self.panels[self.stack[-1]]["text"].append(data)


def p_short(html, i):
    return re.search(rf'id="step-{i}" data-title="[^"]*" data-short="([^"]*)"', html).group(1)


def _tree(html):
    t = Tree()
    t.feed(html)
    return t


def _page(env, path):
    return env[1].get(path).get_data(as_text=True)


def _ids(panel):
    return {a["id"] for _, a in panel["tags"] if a.get("id")} | {panel["attrs"]["id"]}


# ---------------- shared structure ----------------
@pytest.mark.parametrize("path,titles", [("/admin/auth", AUTH_TITLES), ("/admin/fcm", FCM_TITLES),
                                         ("/admin/email", ["SMTP server", "Send a test email"])])
def test_each_setup_page_renders_the_wizard_markup(env, path, titles):
    html = _page(env, path)
    t = _tree(html)
    assert html.count('data-wizard="') == 1
    assert len(t.panels) == len(titles)
    # the stepper: an ordered list, one link per step, number + title
    ol = re.search(r'<ol class="wizard-steps">(.*?)</ol>', html, re.S).group(1)
    assert len(re.findall(r"<li>", ol)) == len(titles)
    for i, title in enumerate(titles, 1):
        assert f'href="#step-{i}"' in ol and (title in ol or p_short(html, i) in ol), (i, title)
        p = t.panels[i - 1]
        assert p["attrs"]["id"] == f"step-{i}" and p["attrs"]["data-title"] == title
        assert p["attrs"]["data-kind"] in ("required", "optional", "info") and p["attrs"]["data-state"] in ("complete", "todo")
        heading = re.search(rf'<h2 class="wizard-heading" tabindex="-1">Step {i} of {len(titles)} &mdash; ', html)
        assert heading, i
    # pager + narrow-screen selector
    # Task 33: the pager buttons are icon buttons (arrow-left / arrow-right) named "Previous step" / "Next step"
    assert re.search(r'<button type="button" class="icon-btn kind-default wizard-back" aria-label="Previous step"', html)
    assert re.search(r'<button type="button" class="icon-btn kind-primary wizard-next" aria-label="Next step"', html)
    assert 'class="wizard-select"' in html and "Go to step" in html


@pytest.mark.parametrize("path", ["/admin/auth", "/admin/fcm", "/admin/email"])
def test_no_javascript_fallback_nothing_is_hidden_in_the_served_html(env, path):
    html = _page(env, path)
    t = _tree(html)
    for p in t.panels:
        assert "hidden" not in p["attrs"], p["attrs"]["id"]
    # the stepper is plain links to the stacked steps; the JS-only state (aria-current, is-ready) is not pre-baked
    assert "aria-current=\"step\"" not in html.split('class="wizard-panels"')[0] and "is-ready" not in html
    assert not re.search(r'class="wizard[^"]*"[^>]*\bhidden\b', html)


@pytest.mark.parametrize("path", ["/admin/auth", "/admin/fcm", "/admin/email", "/admin/firebase-guide", "/admin/settings"])
def test_touched_pages_are_clean_and_load_the_wizard_scripts_in_order(env, path):
    html = _page(env, path)
    assert not INLINE_SCRIPT.search(html) and not INLINE_STYLE.search(html)
    if path in ("/admin/auth", "/admin/fcm", "/admin/email"):
        assert html.index("setupstatus.js") < html.index("wizard.js") < html.index("admin_wizard.js")
        # the wizard must show the right step BEFORE the page scripts try to scroll to a nested anchor
        for later in ("admin_proxytabs.js", "admin_fcm.js", "admin_auth.js", "admin_email.js"):
            if later in html:
                assert html.index("admin_wizard.js") < html.index(later), later
    else:
        assert "data-wizard" not in html


def test_more_detail_blocks_exist_and_are_collapsed(env):
    for path, minimum in (("/admin/auth", 5), ("/admin/fcm", 3), ("/admin/email", 1)):
        html = _page(env, path)
        n = len(re.findall(r'<details class="more"><summary>More detail</summary>', html))
        assert n >= minimum, (path, n)
        assert not re.search(r'<details class="more"[^>]*\bopen\b', html)


# ---------------- /admin/auth ----------------
def test_auth_steps_carry_the_status_kinds_the_stepper_shows(env):
    t = _tree(_page(env, "/admin/auth"))
    kinds = [(p["attrs"]["data-kind"], p["attrs"]["data-state"]) for p in t.panels]
    assert kinds[:3] == [("info", "complete")] * 3
    assert kinds[3][0] == "optional" and kinds[4][0] == "optional"
    assert t.panels[3]["attrs"].get("data-wizard-setup-id") == "authentication"


def test_auth_deep_link_targets_all_live_inside_step_5(env):
    t = _tree(_page(env, "/admin/auth"))
    ids = _ids(t.panels[4])
    for want in ("alt-local", "alt-proxy", "alt-proxy-nginx", "alt-proxy-caddy", "alt-proxy-local", "alt-proxy-header",
                 "alt-localhost", "proxy-tabs", "conf-nginx", "conf-caddy", "conf-local", "conf-strict",
                 "conf-google", "conf-override", "conf-check", "conf-localhost", "csp-picker", "done-csp"):
        assert want in ids, want
    for want in ("done-gconfig", "done-genabled", "done-glogin", "lnk-providers", "lnk-general", "lnk-domains", "fb-form"):
        assert want in _ids(t.panels[3]), want
    assert "signup-form" in _ids(t.panels[2]) and "done-signup" in _ids(t.panels[2])
    assert "done-totp" in _ids(t.panels[1]) and "done-local" in _ids(t.panels[0])


def test_auth_every_copy_button_is_still_present_with_its_block(env):
    html = _page(env, "/admin/auth")
    for name, target in (("nginx", "conf-nginx"), ("caddy", "conf-caddy"), ("local", "conf-local"),
                         ("strict", "conf-strict"), ("google", "conf-google"), ("override", "conf-override"),
                         ("check", "conf-check"), ("localhost", "conf-localhost")):
        assert f'id="copy-{name}"' in html and f'data-copy-target="{target}"' in html, name
        assert f'<pre class="snippet" id="{target}"' in html, target
    # the code blocks are never inside a collapsed More detail
    for m in re.finditer(r'<details class="more">(.*?)</details>', html, re.S):
        assert 'class="snippet"' not in m.group(1)


def test_auth_each_step_keeps_a_purpose_and_a_done_line(env):
    t = _tree(_page(env, "/admin/auth"))
    for i, p in enumerate(t.panels, 1):
        text = "".join(p["text"])
        assert "You're done when" in text, i
        assert ("What it is for" in text) or ("Why this step exists" in text), i


def test_auth_instructions_stay_short_outside_the_more_blocks(env):
    """The wall of text is gone: the visible prose of a step (code blocks and collapsed detail excluded) is short."""
    html = _page(env, "/admin/auth")
    for i, sec in enumerate(re.findall(r'<section class="card step wizard-panel".*?</section>', html, re.S), 1):
        s = re.sub(r"<details class=\"more\">.*?</details>", "", sec, flags=re.S)
        # one proxy tab is visible at a time: its lead text is checked separately below
        s = re.sub(r'<div class="proxy-panel".*?</pre>', "", s, flags=re.S)
        s = re.sub(r'<p class="muted" id="proxy-tabs-hint">.*?</p>', "", s, flags=re.S)
        s = re.sub(r'<span class="muted copy-hint".*?</span>', "", s, flags=re.S)     # the no-JS hint; the script removes it
        s = re.sub(r"<pre\b.*?</pre>", "", s, flags=re.S)
        s = re.sub(r"<table\b.*?</table>", "", s, flags=re.S)
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))
        assert len(text.split()) <= 330, (i, len(text.split()))


def test_step5_alternatives_are_a_choice_group_with_one_panel_each(env):
    html = _page(env, "/admin/auth")
    assert 'id="alt-choices" data-choices' in html
    group = html[html.index('id="alt-choices"'):]
    for i, aid in enumerate(("alt-local", "alt-proxy", "alt-localhost")):
        assert f'<div class="alt-choice" id="{aid}">' in group, aid
    assert "hidden" not in re.search(r'<div class="alt-choice" id="alt-[a-z]+"[^>]*>', group).group(0)
    assert html.index("admin_wizard.js") < html.index("admin_alts.js") < html.index("admin_proxytabs.js")


def test_each_proxy_tab_has_a_short_lead_text(env):
    html = _page(env, "/admin/auth")
    for m in re.finditer(r'<div class="proxy-panel" id="(alt-proxy-[a-z]+)".*?(?=<div class="proxy-panel"|</div>\s*</div>\s*<div class="note-box")', html, re.S):
        s = re.sub(r'<details class="more">.*?</details>', "", m.group(0), flags=re.S)
        s = re.sub(r"<pre\b.*?</pre>", "", s, flags=re.S)
        s = re.sub(r'<span class="muted copy-hint".*?</span>', "", s, flags=re.S)     # the no-JS hint; the script removes it
        words = len(re.sub(r"<[^>]+>", " ", s).split())
        assert words <= 80, (m.group(1), words)


def test_auth_guide_links_into_the_wizard_steps(env):
    g = _page(env, "/admin/firebase-guide")
    assert 'href="/admin/auth#step-4"' in g


# ---------------- /admin/fcm ----------------
def test_fcm_steps_hold_their_forms_and_the_verify_controls(env):
    t = _tree(_page(env, "/admin/fcm"))
    assert {"opts-form", "gs-file", "gs-text", "opts-reset-open", "opts-view", "step1-done"} <= _ids(t.panels[0])
    assert {"sa-form", "sa-text", "sa-file", "sa-reset-open", "sa-done", "sa-howto", "step2-done", "sa-error"} <= _ids(t.panels[1])
    assert {"fcm-configured", "fcm-project", "overall-status", "sa-reinit", "step3-done", "verify-status"} <= _ids(t.panels[2])
    assert all(p["attrs"]["data-kind"] == "required" for p in t.panels)


def test_fcm_verify_step_says_pairing_comes_later_and_keeps_the_advanced_notes(env):
    html = _page(env, "/admin/fcm")
    step3 = re.search(r'<section class="card step wizard-panel" id="step-3".*?</section>', html, re.S).group(0)
    assert "Pairing a phone" in step3 and "later" in step3 and "Probe" in step3
    assert "adv-permissions" in step3 and "adv-api-enabled" in step3


def test_fcm_status_is_no_longer_a_separate_card_above_the_steps(env):
    html = _page(env, "/admin/fcm")
    assert html.index('data-wizard="fcm"') < html.index('id="fcm-configured"')


# ---------------- /admin/email ----------------
def test_email_keeps_the_required_wording(env):
    html = _page(env, "/admin/email")
    assert "<strong>Required</strong> &mdash; needed to email invitations, verification links and two-factor recovery" in html
    t = _tree(html)
    assert t.panels[0]["attrs"]["data-kind"] == "required" and t.panels[0]["attrs"].get("data-wizard-setup-id") == "email"
    assert {"mail-form", "mail-configured"} <= _ids(t.panels[0]) and "test-form" in _ids(t.panels[1])


# ---------------- CSS: nothing is hidden before the script runs ----------------
def _rules():
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(), flags=re.S)
    return re.findall(r"([^{}]+)\{([^{}]*)\}", css)


def test_wizard_css_only_hides_things_once_the_wizard_is_ready():
    """Content (the steps, the stepper links, More detail) is hidden only under .is-ready; before the script runs only the
    JS-only controls (Back/Next pager, the narrow-screen selector) are hidden."""
    hiding = [(sel.strip(), body) for sel, body in _rules() if "wizard" in sel and re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", body)]
    assert hiding, "the narrow-screen and pager rules exist"
    for sel, body in hiding:
        for one in (x.strip() for x in sel.split(",")):
            if ".is-ready" in one and ":not(.is-ready)" not in one:
                continue
            assert ":not(.is-ready)" in one and re.search(r"wizard-(pager|compact)\b", one), f"hides content without .is-ready: {one}"
    assert not any(re.search(r"wizard-(panel|steps|heading)|details\.more", sel) and ".is-ready" not in sel
                   for sel, body in hiding)


def test_wizard_css_respects_reduced_motion_and_is_responsive():
    css = (STATIC / "app.css").read_text()
    assert re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{[^}]*wizard", css)
    assert re.search(r"@media \(max-width: [0-9.]+(rem|px)\)\s*\{[^}]*wizard-steps", css, re.S)
    assert ".wizard-steps li.is-current" in css or ".wizard-steps li.is-current a" in css


# ---------------- hub links ----------------
def test_hub_cards_link_to_the_relevant_wizard_step(tmp_path, clock):
    from test_tokens_and_fcm import GOOD_SA, OPTS, _no_file_env
    app, c, csrf = _no_file_env(tmp_path, clock)

    def hrefs():
        return {i["id"]: i["href"] for i in c.get("/api/v1/admin/setup-status").json["items"]}
    h = hrefs()
    assert h["push"] == "/admin/fcm#step-1"                       # client options missing -> step 1
    assert h["authentication"] == "/admin/auth#step-4" and h["local-signin"] == "/admin/auth#step-1"
    assert h["email"] == "/admin/email" and h["admin"] == "/admin/users"
    c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    assert hrefs()["push"] == "/admin/fcm#step-2"                 # key missing -> step 2
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert hrefs()["push"] == "/admin/fcm#step-3"                 # both saved -> verify


# ---------------- guide: table of contents, no wizard ----------------
def test_guide_has_a_table_of_contents_and_no_wizard(env):
    g = _page(env, "/admin/firebase-guide")
    assert 'id="guide-toc"' in g and "data-wizard" not in g
    toc = re.search(r'<nav[^>]*id="guide-toc".*?</nav>', g, re.S).group(0)
    anchors = re.findall(r'href="#([a-z0-9-]+)"', toc)
    assert len(anchors) >= 6
    for a in anchors:
        assert f'id="{a}"' in g, a
    assert g.count("<h2>Login security help</h2>") == 1
