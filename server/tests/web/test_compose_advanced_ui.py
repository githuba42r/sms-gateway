"""Task 52: the send forms show only To / Message / Send. The sender controls (Device, SIM, contacts sync / forget) live in a settings
popover opened by an icon right of the form title; a recipient help popover replaces the hint line under the To field."""
import re
from pathlib import Path

from test_icon_lint import lint_html, VISIBLE_TEXT_ALLOWED_IDS

PAGES = ("/", "/conversation/%2B61412345678")
STATIC = Path(__file__).resolve().parents[2] / "smsgw/web/static"


def get(user_client, path):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def popup(html):
    m = re.search(r'<div\b[^>]*id="adv-pop"[^>]*>.*?(?=\n  <button|\n  <div class="notice|\n  \{|\n  <section|\Z)', html, re.S)
    assert m
    start = html.index('id="adv-pop"')
    end = html.index('id="send-guard"')
    return html[start:end]


def tag(html, ident):
    m = re.search(r"<\w+\b[^>]*\bid=\"" + re.escape(ident) + r"\"[^>]*>", html)
    assert m, ident
    return m.group(0)


def test_settings_icon_sits_in_the_title_row_and_is_an_accessible_popover_button(user_client):
    for p in PAGES:
        html = get(user_client, p)
        b = tag(html, "adv-btn")
        for needle in ('aria-label="Advanced settings"', 'aria-haspopup="dialog"', 'aria-expanded="false"', 'aria-controls="adv-pop"',
                       'data-popover="adv-pop"', 'type="button"'):
            assert needle in b, (p, needle)
        assert "hidden" in b
        head = re.search(r'<div class="page-head">(.*?)</div>\n', html, re.S).group(1)
        assert "<h2>" in head and 'id="adv-btn"' in head and head.index("<h2>") < head.index('id="adv-btn"'), p
        assert "#i-settings" in head
        d = tag(html, "adv-pop")
        assert 'role="dialog"' in d and 'aria-labelledby="adv-pop-title"' in d
        assert 'aria-label="Close advanced settings"' in tag(html, "adv-close")


def test_device_sim_and_contacts_controls_are_inside_the_popup_only(user_client):
    for p in PAGES:
        html = get(user_client, p)
        pop = popup(html)
        outside = html.replace(pop, "")
        assert 'id="device"' in pop and 'id="sim"' in pop, p
        assert 'id="device"' not in outside and 'id="sim"' not in outside, p
        for keep in ('id="text"', 'id="send-btn"', 'id="send-guard"', 'id="send-guard-text"'):
            assert keep in outside, (p, keep)
    html = get(user_client, "/")
    pop = popup(html)
    for ident in ("contacts-sync", "contacts-forget-reset-open", "contacts-sync-menu", "contacts-note", "contacts-forget-reset-panel"):
        assert f'id="{ident}"' in pop and f'id="{ident}"' not in html.replace(pop, ""), ident
    assert 'aria-label="Sync contacts"' in pop and 'aria-label="Forget synced contacts"' in pop
    assert 'id="contacts-sync"' not in get(user_client, PAGES[1])


def test_status_line_summary_and_hint_are_outside_the_popup(user_client):
    for p in PAGES:
        html = get(user_client, p)
        outside = html.replace(popup(html), "")
        assert re.search(r'id="adv-hint"[^>]*role="status"', outside) and 'id="adv-change"' in outside, p
        assert "hidden" in tag(outside, "adv-summary") and 'aria-describedby="adv-summary"' in tag(outside, "adv-btn")
        assert 'id="adv-summary"' in outside
    html = get(user_client, "/")
    for gone in ("contacts-status", "Last synced", "Enable Contacts sync"):
        assert gone not in html, gone


def test_default_view_does_not_show_the_sender_controls_inline_and_no_inline_handlers(user_client):
    for p in PAGES:
        html = get(user_client, p)
        assert not re.search(r"\son\w+\s*=", html) and not re.search(r"\sstyle\s*=", html), p
        assert not lint_html(html, p)
        assert "<details" not in html.split('id="compose"')[1], p
        assert html.index("composeadv.js") < html.index("compose.js") and html.index("popover.js") < html.index("compose.js"), p
    assert not any(i.startswith("adv-") or i.startswith("to-help") for i in VISIBLE_TEXT_ALLOWED_IDS)    # no allow-list change needed


def test_recipient_help_is_an_icon_button_with_a_popover_and_the_hint_line_is_gone(user_client):
    html = get(user_client, "/")
    b = tag(html, "to-help-btn")
    assert 'aria-label="Help: choosing recipients"' in b and 'aria-expanded="false"' in b and 'aria-controls="to-help-pop"' in b
    assert 'data-popover="to-help-pop"' in b and "hidden" in b and "#i-help" in html
    pop = re.search(r'<div\b[^>]*id="to-help-pop"[^>]*>.*?</div>', html, re.S).group(0)
    assert 'role="dialog"' in pop and "Enter or comma" in pop and "Backspace" in pop and "20 recipients" in pop and "Advanced settings" in pop
    assert 'id="to-help"' not in html and "Type a name or any phone number" not in html
    to = tag(html, "to")
    assert 'aria-describedby="to-error"' in to and 'placeholder=""' in to and 'for="to"' in html


def test_compose_script_uses_the_model_and_keeps_the_payload_contract():
    js = (STATIC / "compose.js").read_text()
    assert "SGComposeAdv" in js and "SGPopover" in js
    assert "device_id: dev || null, sim: sim === \"\" ? null : parseInt(sim, 10)" in js
    pj = (STATIC / "popover.js").read_text()
    assert "Escape" in pj and "pointerdown" in pj and "aria-expanded" in pj and "btn.focus()" in pj
    assert not re.search(r"setAttribute\(\s*[\"']style|cssText|\.innerHTML\s*=", pj)
