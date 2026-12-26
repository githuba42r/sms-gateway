"""Task 33 lint: every button on the site is an icon button with an accessible name, a tooltip and a sprite icon.

Rendered pages (admin + user + public + wizard steps + guide) are parsed; template sources and static/*.js are scanned so that
branches the fixtures do not reach (and JS-built buttons) are covered too.
"""
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

import pytest

from e2e_helpers import make_app
from jobs.conftest import Clock

WEB = Path(__file__).resolve().parents[2] / "smsgw" / "web"
TEMPLATES = WEB / "templates"
STATIC = WEB / "static"
SPRITE_IDS = set(re.findall(r'<symbol id="(i-[a-z-]+)"', (TEMPLATES / "_icons.html").read_text()))

# ---- allow-list ------------------------------------------------------------------------------------------------------------
# Buttons that keep a short visible WORD next to their icon (the accessible name is still aria-label and must contain the visible
# word, WCAG 2.5.3). Everything per-row, repeated or reversible stays icon-only. Each entry says why it is here.
# Extended in Task 35 by the controller decision after the Task 33 review.
VISIBLE_TEXT_ALLOWED_REASONS = {
    # (1) the two exceptions agreed in Task 33
    "setup-submit": "primary submit of the setup form",
    "login-submit": "primary submit of the sign-in form",
    "signup-submit": "primary submit of the signup form",
    "invite-submit": "primary submit of the invitation-accept form",
    "totp-verify": "primary submit of the TOTP second step",
    "totp-activate": "submit of the TOTP enrolment confirmation",
    # (2) single-action / second-step / confirm buttons
    "lost-send": "the one action of the lost-authenticator panel",
    "recovery-continue": "the one action after a recovery code was accepted",
    "recover-go": "the one action of the e-mailed TOTP recovery page (turns 2FA off)",
    "verify-go": "the one action of the e-mailed address verification page",
    "reset-submit": "primary submit of the e-mailed password reset page",
    "forgot-send": "the one action of the login page's forgotten-password panel",
    "gate-confirm-skip": "final confirmation of skipping the 2FA setup gate",
    # phone sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §4.1)
    "phone-submit": "primary submit of the phone sign-in form",
    "phone-resend": "the one action of the phone sign-in waiting panel",
    "phone-retry": "restart after the phone sign-in expired or was refused",
    "phone-totp-verify": "the TOTP step after a phone approval",
    "phone-lost-send": "the one action of the phone flow's lost-authenticator panel (as lost-send)",
    # (3) buttons that erase a one-time secret or change security state: a bare glyph is too easy to hit blind
    "done-secret": "erases a one-time secret from the page (next to the Copy icon): 'Done, clear it'",
    "codes-done": "erases the recovery codes from the page: 'I have saved them'",
    "enrol-begin": "starts the authenticator enrolment (the single action of that panel)",
    "regen-codes": "replaces the recovery codes",
    "disable-2fa": "turns two-factor authentication off",
    "mobile-save": "changes a sign-in identifier (the account mobile number, phone sign-in)",
    "password-save": "changes the password and signs out every other browser (Task 71)",
    "sessions-revoke": "signs out every other browser of the account (Task 71)",
    # (3b) the account dialog (templates/_account_dialog.html): the same security actions as on the Account security page
    "acct-password-save": "changes the password and signs out every other browser (as password-save)",
    "acct-2fa-begin": "starts the authenticator enrolment (as enrol-begin)",
    "acct-2fa-activate": "submit of the TOTP enrolment confirmation (as totp-activate)",
    "acct-codes-done": "erases the recovery codes from the dialog (as codes-done)",
    "acct-2fa-disable": "turns two-factor authentication off (as disable-2fa)",
    # (3c) the header: the signed-in name is the visible word of the "Your account" button (icon + name; icon only on phones)
    "account-open": "the signed-in username in the header opens the account dialog",
    # (4) Google sign-in: icon + the word 'Google' (brand-neutral hand-drawn mark)
    "google-signin": "login page Google button",
    "invite-google": "invitation page Google button",
    # (5) ONE primary action per setup-wizard step (the prose names it, and touch has no hover)
    "opts-submit": "FCM wizard step 1",
    "sa-submit": "FCM wizard step 2",
    "sa-reinit": "FCM wizard step 3",
    "policy-save": "Authentication wizard step 3",
    "gconfig-save": "Authentication wizard step 4",
    "mail-save": "Email wizard step 1",
    "test-send": "Email wizard step 2",
    "phone-signin-save": "Authentication wizard step 6",
}
VISIBLE_TEXT_ALLOWED_IDS = set(VISIBLE_TEXT_ALLOWED_REASONS)
# the final red confirm of a Reset / Delete panel (its text is the panel copy, e.g. "Yes, reset the client options")
VISIBLE_TEXT_ALLOWED_PATTERNS = [re.compile(r".+-reset-confirm$"),
    # Task 46: the six main-navigation links. They are icon-only on wide screens (CSS clips the word), but the word is part of the
    # link so the mobile hamburger menu can show icon + label (a bare glyph list is not understandable) and the accessible name
    # equals the visible word (WCAG 2.5.3). The hamburger itself (nav-toggle) is NOT in this list: it stays icon-only.
    re.compile(r"^nav-(messages|conversations|contacts|devices|webhooks|tokens|users|settings)$")]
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
USER_PAGES = ["/", "/conversation/%2B61412345678", "/contacts", "/devices", "/devices/pair", "/webhooks", "/tokens", "/account/security"]
ADMIN_PAGES = ["/admin/settings", "/admin/fcm", "/admin/auth", "/admin/audit", "/admin/firebase-guide", "/admin/email",
               "/admin/users", "/account/security"]
PUBLIC = ["/login", "/signup", "/invite/" + "A" * 43, "/totp/recover/" + "A" * 43, "/verify-email/" + "A" * 43,
          "/password-reset/" + "A" * 43]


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


def _labels(html):
    c = Collector()
    c.feed(html)
    return [b["attrs"].get("aria-label") for b in c.controls if b["attrs"].get("role") not in NON_ICON_ROLES]


def test_button_names_are_unique_within_each_page(env, user_client):
    """Two controls with the same accessible name on one page cannot be told apart by a screen-reader user."""
    app, admin, _ = env
    uc, _ = user_client
    problems = []
    for client, paths in ((admin, ADMIN_PAGES), (uc, USER_PAGES), (app.test_client(), PUBLIC)):
        for p in paths:
            labels = _labels(client.get(p).get_data(as_text=True))
            problems += [f"{p}: {l!r} x{n}" for l, n in Counter(labels).items() if n > 1]
    assert not problems, "\n".join(problems)


def test_allow_list_has_no_stale_entries():
    """Every allow-listed id is a real control (template or JS) that really carries a visible word."""
    macro_ids = {}
    for f in _sources():
        for m in re.finditer(r"icon_button\(\s*(?:prefix\s*~\s*)?[\"']([\w-]+)[\"'][^)]*text=", f.read_text()):
            macro_ids[m.group(1)] = f.name
    js_ids = set()
    for f in STATIC.glob("*.js"):
        js_ids |= set(re.findall(r"id:\s*[\"']([\w-]+)[\"'][^}]*\btext:", f.read_text()))
    missing = sorted(i for i in VISIBLE_TEXT_ALLOWED_IDS if i not in macro_ids and i not in js_ids)
    assert not missing, f"allow-listed ids without a visible word in any template/JS: {missing}"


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
    assert not re.search(r"\.icon-btn[^{]*::after", css), "the tooltip is a body-level portal now, not a clipped pseudo-element"
    assert re.search(r"\.sg-tip\s*\{[^}]*position:\s*fixed", css)
    assert "min-width: 40px" in css and "min-height: 40px" in css
    assert re.search(r"\.icon-btn:focus-visible\s*\{[^}]*outline", css)


def test_tooltip_portal_is_csp_safe_and_dismissible():
    js = (STATIC / "app.js").read_text()
    assert 'class: "sg-tip"' in js and "document.body.appendChild(tipEl)" in js
    assert "Escape" in js and "focusin" in js and ":focus-visible" in js and "pointerover" in js
    # positions go through the CSSOM only: no style attribute, no cssText, no HTML strings
    assert not re.search(r"setAttribute\(\s*[\"']style|cssText|\.innerHTML\s*=|insertAdjacentHTML", js)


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


def test_js_icon_button_text_is_allow_listed():
    """SG.iconButton({text}) puts a word next to the icon: only for an allow-listed id."""
    bad = []
    for f in sorted(STATIC.glob("*.js")):
        t = f.read_text()
        for m in re.finditer(r"SG\.iconButton\(\{", t):
            depth, i = 1, m.end()
            while depth and i < len(t):
                depth += {"{": 1, "}": -1}.get(t[i], 0)
                i += 1
            body = t[m.end():i]
            if re.search(r"\btext\s*:", body):
                idm = re.search(r"\bid\s*:\s*[\"']([\w-]+)[\"']", body)
                if not idm or not _text_allowed(idm.group(1)):
                    bad.append(f"{f.name}: iconButton with visible text and no allow-listed id: {body[:60]!r}")
    assert not bad, "\n".join(bad)


def test_js_never_rewrites_a_button_s_visible_text_for_state():
    """State changes (Validating..., Copied) go to an aria-live region; buttons only swap icon/aria-busy."""
    bad = []
    for f in sorted(STATIC.glob("*.js")):
        t = f.read_text()
        # variables that hold a button: createElement("button"), SG.iconButton(...), SG.tabButton(...), getElementById("...-btn")
        names = set(re.findall(r"""\b(\w+)\s*=\s*(?:document\.createElement\(\s*["']button["']|(?:window\.)?SG\.iconButton\(|(?:window\.)?SG\.tabButton\()""", t))
        for n, line in enumerate(t.splitlines(), 1):
            if re.search(r"""(btn|button|confirm|submit)\w*\.(textContent|innerText)\s*=""", line, re.I):
                bad.append(f"{f.name}:{n}: {line.strip()[:80]}")
            for v in names:
                if re.search(rf"\b{v}\.(textContent|innerText|innerHTML)\s*=", line) and f.name != "app.js":
                    bad.append(f"{f.name}:{n}: {line.strip()[:80]}")
    assert not bad, "\n".join(bad)


def _iconbutton_calls(t):
    for m in re.finditer(r"SG\.iconButton\(\{", t):
        depth, i = 1, m.end()
        while depth and i < len(t):
            depth += {"{": 1, "}": -1}.get(t[i], 0)
            i += 1
        yield t[m.end():i]


# ---- Task 35: one glyph per meaning, shield-off for turning 2FA off ----------------------------------------------------------
def _all_macro_calls():
    for f in _sources():
        if f.name == "_macros.html":
            continue
        for m in re.finditer(r"icon_(?:button|link)\(([^)]*(?:\([^)]*\)[^)]*)*)\)", f.read_text()):
            yield f.name, m.group(1)


def test_every_turn_off_two_factor_control_uses_the_slashed_shield():
    seen = 0
    for name, args in _all_macro_calls():
        if re.search(r"(?i)turn off two-factor|disable-2fa|disable two-factor", args):
            seen += 1
            assert re.search(r"""["']shield-off["']""", args), (name, args[:90])
    for f in STATIC.glob("*.js"):
        t = f.read_text()
        for body in _iconbutton_calls(t):
            if re.search(r"(?i)turn off two-factor|disable-2fa", body):
                seen += 1
                assert re.search(r"""icon\s*:\s*["']shield-off["']""", body), (f.name, body[:90])
        for m in re.finditer(r"icon:\s*[\"']([\w-]+)[\"'],\s*label:\s*[\"']Turn off two-factor", t):    # action specs (adminlogic.js)
            seen += 1
            assert m.group(1) == "shield-off", f.name
    assert seen >= 3
    # the plain shield (tick) never means "turn off"
    for name, args in _all_macro_calls():
        if re.search(r"""["']shield["']""", args):
            assert not re.search(r"(?i)turn off|disable", args), (name, args[:90])


def test_icon_overloads_are_gone():
    logic = (STATIC / "adminlogic.js").read_text()      # the row-action specs (icon + name) live in this DOM-free module
    devices = (STATIC / "devices.js").read_text()
    hooks = (STATIC / "webhooks.js").read_text()
    detail = (STATIC / "admin_user_detail.js").read_text()
    assert re.search(r'icon: "unlock", label: "Unblock "', logic) and re.search(r'icon: "unlock", label: "Unblock device ', logic)
    assert re.search(r'btn\("unlock", "Unblock this user', detail)
    assert re.search(r'act\("activity", "Probe ', devices), "Probe is a pulse, not a play button"
    assert re.search(r'act\("star", "Make ', devices)
    assert 'w.enabled ? "pause" : "play"' in hooks and '"ban"' not in hooks     # Block is the only ban
    assert re.search(r'btn\("zap", "Send a test event', hooks)
    # a check mark only ever means done / confirm; no overloaded uses remain
    for name, text in (("adminlogic.js", logic), ("devices.js", devices), ("webhooks.js", hooks), ("admin_user_detail.js", detail)):
        assert not re.search(r'["\']check["\']', text), name


def test_secret_erasing_buttons_have_words_and_stand_apart_from_copy():
    for page in ("tokens", "webhooks", "admin_users"):
        t = (TEMPLATES / f"{page}.html").read_text()
        m = re.search(r'icon_button\("done-secret"[^)]*\)', t)
        assert m and 'text="Done, clear it"' in m.group(0) and "eye-off" in m.group(0) and "danger" in m.group(0), page
        assert re.search(r'class="secret-erase"', t), f"{page}: the erase button sits in its own row"
    t = (TEMPLATES / "security.html").read_text()
    m = re.search(r'icon_button\("codes-done"[^)]*\)', t)
    assert m and 'text="I have saved them"' in m.group(0) and "eye-off" in m.group(0)
    # the Copy icon confirms with a check; neither erase button uses that glyph
    assert 'flashIcon(btn, "check", "Copied")' in (STATIC / "app.js").read_text()


def test_busy_states_announce_through_an_aria_live_region():
    """setBusy(btn, true, "message") writes to #sg-live; every busy caller outside admin_fcm (which has its own status line) passes one."""
    assert 'id="sg-live"' in (TEMPLATES / "base.html").read_text() and 'aria-live="polite"' in (TEMPLATES / "base.html").read_text()
    assert "announce(" in (STATIC / "app.js").read_text()
    start = re.compile(r"SG\.setBusy\(\s*\w+\s*,\s*(?:true|!!b)\b")           # a call that turns busy ON
    with_message = re.compile(start.pattern + r'\s*,\s*"[^"]+"\s*\)')              # ... and passes a string message
    bad = []
    for f in sorted(STATIC.glob("*.js")):
        if f.name in ("app.js", "admin_fcm.js", "icons.js"):
            continue
        text = f.read_text()
        for m in start.finditer(text):
            if not with_message.match(text, m.start()):
                bad.append(f"{f.name}: {text[m.start():m.start() + 70]!r} has no message")
    assert not bad, bad
