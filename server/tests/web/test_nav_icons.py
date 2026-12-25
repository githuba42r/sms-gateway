"""Task 46: the main navigation is icon-only links on wide screens and a hamburger disclosure on narrow ones."""
import re
from html.parser import HTMLParser
from pathlib import Path

from test_icon_lint import SPRITE_IDS, VISIBLE_TEXT_ALLOWED_IDS, VISIBLE_TEXT_ALLOWED_PATTERNS

WEB = Path(__file__).resolve().parents[2] / "smsgw" / "web"
USER_NAV = [("/", "Messages", "message"), ("/conversations", "Conversations", "message"), ("/contacts", "Contacts", "users"), ("/devices", "Devices", "phone"), ("/webhooks", "Webhooks", "link"),
            ("/tokens", "API tokens", "key")]
ADMIN_NAV = [("/admin/users", "Users", "users"), ("/admin/settings", "Settings", "settings")]


class NavParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_nav = False
        self.links, self.toggle, self.nav, self.list = [], None, None, None
        self._cur = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav" and a.get("aria-label") == "Main":
            self.in_nav, self.nav = True, a
        elif self.in_nav and tag == "ul":
            self.list = a
        elif self.in_nav and tag == "a":
            self._cur = {"attrs": a, "uses": [], "text": ""}
        elif self.in_nav and tag == "button":
            self.toggle = {"attrs": a, "uses": [], "text": ""}
            self._cur = self.toggle
        elif self.in_nav and tag == "use" and self._cur is not None:
            self._cur["uses"].append(a.get("href"))

    def handle_data(self, d):
        if self._cur is not None:
            self._cur["text"] += d

    def handle_endtag(self, tag):
        if tag == "nav":
            self.in_nav = False
        elif tag == "a" and self._cur is not None:
            self.links.append(self._cur); self._cur = None
        elif tag == "button":
            self._cur = None


def parse(html):
    p = NavParser(); p.feed(html); return p


def test_user_nav_is_icon_links_with_unique_names_and_sprite_icons(env, user_client):
    uc, _ = user_client
    p = parse(uc.get("/devices").get_data(as_text=True))
    assert [(l["attrs"]["href"], l["attrs"]["aria-label"]) for l in p.links] == [(h, n) for h, n, _ in USER_NAV]
    for l, (_, name, icon) in zip(p.links, USER_NAV):
        a = l["attrs"]
        assert a["aria-label"] == a["title"] == a["data-tip"] == name
        assert "icon-btn" in a["class"].split() and "nav-link" in a["class"].split()
        assert l["uses"] == [f"#i-{icon}"] and f"i-{icon}" in SPRITE_IDS
        assert l["text"].strip() == name          # the word exists for the mobile menu (CSS hides it on wide screens)
        assert a["id"].startswith("nav-")


def test_admin_nav_is_icon_links(env):
    _, admin, _ = env
    p = parse(admin.get("/admin/users").get_data(as_text=True))
    assert [(l["attrs"]["href"], l["attrs"]["aria-label"]) for l in p.links] == [(h, n) for h, n, _ in ADMIN_NAV]
    assert [l["uses"] for l in p.links] == [[f"#i-{i}"] for _, _, i in ADMIN_NAV]


def test_current_page_is_marked_with_aria_current(env, user_client):
    uc, _ = user_client
    for path, expect in (("/", "Messages"), ("/conversations", "Conversations"), ("/conversation/%2B61412345678", "Conversations"), ("/contacts", "Contacts"), ("/devices", "Devices"),
                         ("/devices/pair", "Devices"), ("/webhooks", "Webhooks"), ("/tokens", "API tokens")):
        p = parse(uc.get(path).get_data(as_text=True))
        cur = [l["attrs"]["aria-label"] for l in p.links if l["attrs"].get("aria-current") == "page"]
        assert cur == [expect], (path, cur)
    p = parse(uc.get("/account/security").get_data(as_text=True))
    assert not [l for l in p.links if "aria-current" in l["attrs"]]
    _, admin, _ = env
    for path, expect in (("/admin/users", "Users"), ("/admin/settings", "Settings"), ("/admin/fcm", "Settings")):
        p = parse(admin.get(path).get_data(as_text=True))
        assert [l["attrs"]["aria-label"] for l in p.links if l["attrs"].get("aria-current") == "page"] == [expect], path


def test_hamburger_is_hidden_until_js_and_wired_to_the_list(env, user_client):
    uc, _ = user_client
    p = parse(uc.get("/").get_data(as_text=True))
    t = p.toggle["attrs"]
    assert t["id"] == "nav-toggle" and t["aria-label"] == t["title"] == t["data-tip"] == "Menu"
    assert t["aria-expanded"] == "false" and t["aria-controls"] == p.list["id"] == "nav-links"
    assert "hidden" in t                       # without JavaScript the nav stays a plain list of links
    assert p.toggle["uses"] == ["#i-menu"] and p.toggle["text"].strip() == ""
    assert "i-menu" in SPRITE_IDS
    assert "data-navmenu" in p.nav


def test_no_inline_handlers_or_styles_in_the_header(env, user_client):
    uc, _ = user_client
    html = uc.get("/").get_data(as_text=True)
    header = re.search(r"<header.*?</header>", html, re.S).group(0)
    assert not re.search(r"\son[a-z]+\s*=|\sstyle\s*=|javascript:", header)
    scripts = re.findall(r'<script[^>]*src="([^"]+)"', html)
    assert any(s.endswith("navmenu.js") for s in scripts)
    assert not re.search(r"<script(?![^>]*\ssrc=)[^>]*>", html)


def test_navmenu_script_served_and_css_has_the_mobile_menu(env):
    _, admin, _ = env
    assert admin.get("/static/navmenu.js").status_code == 200
    css = (WEB / "static" / "app.css").read_text()
    assert re.search(r"@media \(max-width: 40rem\)[^{]*\{[^@]*nav-links", css, re.S)
    assert re.search(r"prefers-reduced-motion: reduce\)[^}]*\{[^}]*nav-links", css, re.S) or "sg-nav-in" in css and "animation: none" in css
    assert re.search(r"\.top nav \.nav-link[^{]*\{[^}]*min-height: 44px", css)
    assert re.search(r"nav-link\[aria-current=\"page\"\][^{]*\{[^}]*(border-bottom|box-shadow)", css)   # not by colour alone


def test_nav_words_are_the_documented_lint_exception():
    from test_icon_lint import _text_allowed
    for i in ("nav-messages", "nav-devices", "nav-webhooks", "nav-tokens", "nav-users", "nav-settings"):
        assert _text_allowed(i), i
    assert not _text_allowed("nav-toggle")     # the hamburger itself stays icon-only
    assert VISIBLE_TEXT_ALLOWED_PATTERNS


def test_new_icons_are_in_the_sprite_and_in_icons_js():
    js = (WEB / "static" / "icons.js").read_text()
    for n in ("message", "phone", "link", "users", "menu"):
        assert f"i-{n}" in SPRITE_IDS and f'"{n}"' in js
