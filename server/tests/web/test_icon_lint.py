"""Task 33 lint: every button on the site is an icon button with an accessible name, a tooltip and a sprite icon.

Rendered pages (admin + user + public + wizard steps + guide) are parsed; template sources and static/*.js are scanned so that
branches the fixtures do not reach (and JS-built buttons) are covered too.
"""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from e2e_helpers import make_app
from jobs.conftest import Clock

WEB = Path(__file__).resolve().parents[2] / "smsgw" / "web"
TEMPLATES = WEB / "templates"
STATIC = WEB / "static"
SPRITE_IDS = set(re.findall(r'<symbol id="(i-[a-z-]+)"', (TEMPLATES / "_icons.html").read_text()))

# ---- allow-lists -----------------------------------------------------------------------------------------------------------
# Buttons that keep a visible WORD next to their icon (the accessible name is still aria-label). Proposed by the controller and
# kept unless the user overrules: (1) the final red confirm button of a Reset/Delete/skip confirmation panel, whose text is set
# from the panel copy ("Reset key"); (2) the primary submit of /setup, /login, /signup, invitation accept and the TOTP /
# second-step forms, plus the single action of the e-mail link pages (verify e-mail, TOTP recovery).
VISIBLE_TEXT_ALLOWED_IDS = {
    "setup-submit", "login-submit", "totp-verify", "lost-send", "recovery-continue", "signup-submit", "invite-submit",
    "totp-activate", "recover-go", "verify-go", "gate-confirm-skip",
}
VISIBLE_TEXT_ALLOWED_PATTERNS = [re.compile(r".+-reset-confirm$")]
# A tab (role="tab") is named by its visible words (nginx, Caddy ...) and is created through SG.tabButton, not an action button.
NON_ICON_ROLES = {"tab"}


def _text_allowed(bid):
    return bid in VISIBLE_TEXT_ALLOWED_IDS or any(p.match(bid or "") for p in VISIBLE_TEXT_ALLOWED_PATTERNS)


class Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.controls = []     # dicts: tag, attrs, uses[], text
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "style" in a:
            self.errors.append(f"inline style on <{tag}>")
        if tag in ("button", "a") and (tag == "button" or "icon-btn" in (a.get("class") or "") or a.get("role") == "button"
                                       or "button" in (a.get("class") or "").split()):
            self.stack.append({"tag": tag, "attrs": a, "uses": [], "text": ""})
        elif tag == "use" and self.stack:
            self.stack[-1]["uses"].append(a.get("href"))
        elif tag == "input" and a.get("type") in ("submit", "button", "image", "reset"):
            self.errors.append(f"<input type={a.get('type')}> is a button without an icon")

    def handle_data(self, data):
        if self.stack:
            self.stack[-1]["text"] += data

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1]["tag"] == tag:
            self.controls.append(self.stack.pop())


def lint_html(html, where):
    c = Collector()
    c.feed(html)
    problems = list(f"{where}: {e}" for e in c.errors)
    for b in c.controls:
        a, bid = b["attrs"], b["attrs"].get("id") or b["attrs"].get("data-testid") or "?"
        name = f"{where} <{b['tag']} id={bid!r} text={b['text'].strip()[:30]!r}>"
        if a.get("role") in NON_ICON_ROLES:
            continue
        cls = (a.get("class") or "").split()
        if "button" in cls or "icon-btn" not in cls:
            problems.append(f"{name}: not an icon button (use icon_button / icon_link)")
            continue
        for attr in ("aria-label", "title", "data-tip"):
            if not (a.get(attr) or "").strip():
                problems.append(f"{name}: missing/empty {attr}")
        if len({a.get("aria-label"), a.get("title"), a.get("data-tip")}) != 1:
            problems.append(f"{name}: aria-label / title / data-tip differ")
        if not b["uses"]:
            problems.append(f"{name}: no <svg><use> icon")
        for u in b["uses"]:
            if not u or u.lstrip("#") not in SPRITE_IDS:
                problems.append(f"{name}: icon {u!r} is not in the sprite")
        visible = re.sub(r"\s+", " ", b["text"]).strip()
        if visible:
            if not _text_allowed(a.get("id")):
                problems.append(f"{name}: visible text {visible!r} is not allow-listed")
            elif visible.lower() not in (a.get("aria-label") or "").lower():
                problems.append(f"{name}: accessible name {a.get('aria-label')!r} does not contain the visible text (WCAG 2.5.3)")
    return problems


# ---- rendered pages --------------------------------------------------------------------------------------------------------
USER_PAGES = ["/", "/conversation/%2B61412345678", "/devices", "/devices/pair", "/webhooks", "/tokens", "/account/security"]
ADMIN_PAGES = ["/admin/settings", "/admin/fcm", "/admin/auth", "/admin/audit", "/admin/firebase-guide", "/admin/email",
               "/admin/users", "/account/security"]
PUBLIC = ["/login", "/signup", "/invite/" + "A" * 43, "/totp/recover/" + "A" * 43, "/verify-email/" + "A" * 43]


def test_every_rendered_page_has_only_labelled_icon_buttons(env, user_client):
    app, admin, _ = env
    uc, _ = user_client
    problems = []
    for client, paths in ((admin, ADMIN_PAGES), (uc, USER_PAGES), (app.test_client(), PUBLIC)):
        for p in paths:
            r = client.get(p)
            assert r.status_code == 200, p
            problems += lint_html(r.get_data(as_text=True), p)
    for a in app.extensions["smsgw"].repos.accounts.list_all():
        problems += lint_html(admin.get(f"/admin/users/{a.id}").get_data(as_text=True), f"/admin/users/{a.username}")
    assert not problems, "\n".join(problems)


def test_setup_page_buttons(tmp_path):
    app, _, _ = make_app(tmp_path, Clock())
    r = app.test_client().get("/setup")
    assert r.status_code == 200
    assert not lint_html(r.get_data(as_text=True), "/setup")


def test_wizard_pages_have_icon_pager_and_labelled_steps(env):
    _, admin, _ = env
    for p in ("/admin/fcm", "/admin/auth", "/admin/email"):
        html = admin.get(p).get_data(as_text=True)
        assert 'class="icon-btn kind-default wizard-back"' in html or "wizard-back" in html
        assert re.search(r'aria-label="Previous step[^"]*"', html) and re.search(r'aria-label="Next step[^"]*"', html), p


# ---- template sources (branches the fixtures do not render) --------------------------------------------------------------------
def _sources():
    return sorted(TEMPLATES.glob("*.html"))


def test_no_raw_button_markup_outside_the_macros():
    bad = []
    for f in _sources():
        if f.name == "_macros.html":
            continue
        t = re.sub(r"\{#.*?#\}", "", f.read_text(), flags=re.S)       # comments may mention <button>
        for m in re.finditer(r"<button\b|<input[^>]+type=[\"'](?:submit|button)|class=\"button|role=\"button\"", t):
            bad.append(f"{f.name}: {m.group(0)}")
    assert not bad, "\n".join(bad)


def test_every_macro_call_has_a_known_icon_and_a_nonempty_label():
    bad = []
    for f in _sources():
        if f.name == "_macros.html":
            continue
        t = f.read_text()
        for m in re.finditer(r"icon_(?:button|link)\(([^)]*(?:\([^)]*\)[^)]*)*)\)", t):
            args = m.group(1)
            ids = re.findall(r"""["']([a-z-]+)["']""", args)
            icons = [i for i in ids if "i-" + i in SPRITE_IDS]
            if not icons:
                bad.append(f"{f.name}: no known icon in {args[:60]!r}")
            if re.search(r"""["']\s*["']""", args.split(",")[2] if args.count(",") >= 2 else "x"):
                bad.append(f"{f.name}: empty label in {args[:60]!r}")
    assert not bad, "\n".join(bad)


def test_tooltips_are_class_based_no_inline_styles_anywhere():
    for f in _sources():
        assert not re.search(r"\sstyle\s*=", f.read_text()), f.name
    css = (STATIC / "app.css").read_text()
    assert ".icon-btn:hover::after" in css and ".icon-btn:focus-visible::after" in css
    assert "min-width: 40px" in css and "min-height: 40px" in css
    assert re.search(r"\.icon-btn:focus-visible\s*\{[^}]*outline", css)


# ---- JavaScript ----------------------------------------------------------------------------------------------------------------
HELPER = "app.js"


def test_js_creates_buttons_only_through_the_helper():
    bad = []
    for f in sorted(STATIC.glob("*.js")):
        if f.name == HELPER:
            continue
        t = f.read_text()
        for m in re.finditer(r"""createElement\(\s*["']button["']|\bel\(\s*["']button["']|<button\b|createElement\(\s*["']input["']|class:\s*["'][^"']*\bbutton\b""", t):
            bad.append(f"{f.name}: {m.group(0)}")
    assert not bad, "\n".join(bad)


def test_js_icon_button_calls_have_label_and_a_known_icon():
    bad = []
    for f in sorted(STATIC.glob("*.js")):
        t = f.read_text()
        for m in re.finditer(r"SG\.iconButton\(\{", t):
            depth, i = 1, m.end()
            while depth and i < len(t):
                depth += {"{": 1, "}": -1}.get(t[i], 0)
                i += 1
            body = t[m.end():i]
            if not re.search(r"\blabel\s*:", body):
                bad.append(f"{f.name}: iconButton without label: {body[:50]!r}")
            im = re.search(r"""\bicon\s*:\s*(?:["']([a-z-]+)["']|(\w+))""", body)
            if not im:
                bad.append(f"{f.name}: iconButton without an icon: {body[:50]!r}")
            elif im.group(1) and "i-" + im.group(1) not in SPRITE_IDS:       # a variable icon is checked at run time (I.href throws)
                bad.append(f"{f.name}: iconButton with unknown icon {im.group(1)}")
        for m in re.finditer(r"""(?:setIcon|flashIcon|SG\.icon)\(\s*[\w.]+,\s*["']([a-z-]+)["']""", t):
            if "i-" + m.group(1) not in SPRITE_IDS:
                bad.append(f"{f.name}: unknown icon {m.group(1)}")
    assert not bad, "\n".join(bad)


def test_js_never_rewrites_a_button_s_visible_text_for_state():
    """State changes (Validating..., Copied) go to an aria-live region; buttons only swap icon/aria-busy."""
    bad = []
    for f in sorted(STATIC.glob("*.js")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"""(btn|button|confirm|submit)\w*\.(textContent|innerText)\s*=""", line, re.I):
                bad.append(f"{f.name}:{n}: {line.strip()[:80]}")
    assert not bad, "\n".join(bad)
