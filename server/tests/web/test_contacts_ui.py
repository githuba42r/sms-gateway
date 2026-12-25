"""Task 41: the recipient combobox / contacts UI markup (server-rendered parts) and the static JS rules."""
import re
from pathlib import Path

from test_icon_lint import STATIC, TEMPLATES, VISIBLE_TEXT_ALLOWED_REASONS, lint_html

STATIC_JS = ["contactsmodel.js", "contactspanel.js", "recipientfield.js", "contactbookmodel.js", "contactspage.js"]


def page(user_client, path="/"):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def tag(html, ident):
    m = re.search(r"<(\w+)\b[^>]*\bid=\"" + re.escape(ident) + r"\"[^>]*>", html)
    assert m, ident
    return m.group(0)


def test_combobox_aria_attributes_on_the_recipient_input(user_client):
    html = page(user_client)
    t = tag(html, "to")
    for needle in ('role="combobox"', 'aria-autocomplete="list"', 'aria-expanded="false"', 'aria-controls="to-listbox"',
                   'aria-haspopup="listbox"', 'autocomplete="off"'):
        assert needle in t, needle
    assert "required" not in t           # chips satisfy the requirement; the field validates itself
    lb = tag(html, "to-listbox")
    assert 'role="listbox"' in lb and "hidden" in lb and 'aria-label="Matching contacts"' in lb
    assert 'for="to"' in html and 'id="to-label"' in html
    assert 'role="status"' in tag(html, "to-status") and 'aria-live="polite"' in tag(html, "to-status")
    assert 'role="alert"' in tag(html, "to-error")
    assert 'aria-label="Recipients"' in tag(html, "to-chips")
    assert 'id="contacts-status"' not in html                       # Task 52: no "Last synced" line / empty hint in the form


def test_home_has_sync_and_forget_controls_with_unique_names(user_client):
    html = page(user_client)
    assert 'aria-label="Sync contacts"' in tag(html, "contacts-sync")
    assert 'aria-label="Forget synced contacts"' in tag(html, "contacts-forget-reset-open")
    assert 'id="contacts-forget-reset-panel"' in html and 'type="checkbox" id="contacts-forget-reset-ack"' in html
    assert "I understand" in html
    assert not lint_html(html, "/")
    labels = re.findall(r'aria-label="([^"]+)"', html)
    assert [l for l in set(labels) if labels.count(l) > 1] == []


def test_home_and_devices_load_the_contacts_scripts_in_order(user_client):
    html = page(user_client)
    order = [html.index(f"{n}.js") for n in ("contactsmodel", "contactspanel", "recipientfield", "compose", "home")]
    assert order == sorted(order)
    dev = page(user_client, "/devices")
    assert "contactsmodel.js" in dev and "contactspanel.js" in dev and 'id="contacts-forget-reset-panel"' in dev
    assert 'id="contact-rows"' not in dev and 'id="contacts-card"' not in dev
    assert "fcmlogic.js" in html and "fcmlogic.js" in dev           # the confirm state machine is shared with the Reset panels


def test_devices_page_has_forget_panel_and_no_inline_script_or_style(user_client):
    for path in ("/", "/devices"):
        html = page(user_client, path)
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert not re.search(r"\sstyle\s*=", html), path
        assert not re.search(r"\son(click|input|change|keydown|focus|blur)\s*=", html), path
        assert not lint_html(html, path)


def test_conversation_page_keeps_the_fixed_number_and_has_no_recipient_field(user_client):
    html = page(user_client, "/conversation/%2B61412345678")
    assert 'id="to"' not in html and "recipientfield.js" not in html


def test_allow_list_unchanged_by_contacts():
    assert not [k for k in VISIBLE_TEXT_ALLOWED_REASONS if "contact" in k or "forget" in k or "recipient" in k]


def test_forget_confirm_matches_the_reset_confirm_lint_pattern():
    assert re.search(r'forget_panel\(prefix\)', (TEMPLATES / "_contacts_forget.html").read_text())
    assert 'prefix ~ "-reset-confirm"' in (TEMPLATES / "_contacts_forget.html").read_text()


def test_contacts_js_has_no_web_storage_no_html_strings_no_raw_buttons():
    for f in STATIC_JS:
        src = (STATIC / f).read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("//"))
        assert not re.search(r"localStorage|sessionStorage|indexedDB|document\.cookie", code, re.I), f
        assert not re.search(r"innerHTML|insertAdjacentHTML|outerHTML|cssText|setAttribute\(\s*[\"']style|createElement\(\s*[\"']button", code), f
        assert not re.search(r"console\.(log|debug|info)", code), f          # contacts are never logged


def test_compose_js_still_posts_the_to_list_and_keeps_thread_number():
    js = (STATIC / "compose.js").read_text()
    assert "opts.number() : opts.number) || (opts.recipients && opts.recipients.recipients())" in js
    assert '"/api/v1/messages"' in js


def test_admin_pages_do_not_load_contacts_code(env):
    app, admin, _ = env
    for p in ("/admin/users", "/admin/settings", "/admin/audit"):
        html = admin.get(p).get_data(as_text=True)
        assert "contactsmodel" not in html and "recipientfield" not in html and "contactspanel" not in html, p


def test_device_card_has_the_sync_and_forget_icon_buttons_task45():
    js = (STATIC / "devices.js").read_text()
    assert 'act("users", D.syncLabel(name)' in js and 'act("trash", D.forgetLabel(name)' in js
    assert "P.syncDevice(" in js and "mountForget(" in js and "contactRow" not in js and "contact-rows" not in js
    assert "users" in re.findall(r'<symbol id="i-([a-z-]+)"', (TEMPLATES / "_icons.html").read_text())


def test_devices_page_has_no_separate_contacts_section_task45(user_client):
    dev = page(user_client, "/devices")
    assert 'id="contacts-hint"' in dev and "<h2" not in dev.split('id="contacts-hint"')[1].split("</main>")[0]
