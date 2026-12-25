"""Task 64: MMS attachments outside the Conversations thread: the Messages page (send card is the drop target), the Contacts page
(drop on a row opens a composer) and the shared composer glue (mms.js with a `pane`), all CSP-safe DOM glue."""
import re
from pathlib import Path

from test_icon_lint import lint_html

STATIC = Path(__file__).resolve().parents[2] / "smsgw/web/static"


def get(user_client, path):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True), r


def order(html, names):
    pos = [html.index(f"{n}.js") for n in names]
    assert pos == sorted(pos), names


def test_messages_page_has_the_mms_controls_and_scripts(user_client):
    html, r = get(user_client, "/")
    assert 'id="send-card"' in html and 'id="drop-overlay"' in html and 'id="mms-attach"' in html
    assert 'aria-label="Attach files (picture message)"' in html and 'id="mms-chips"' in html and 'id="mms-meter"' in html
    assert 'id="mms-subject"' in html and 'id="mms-beta"' in html and 'id="mms-reason"' in html
    assert re.search(r'<textarea name="text" id="text"[^>]* required', html)         # SMS behaviour unchanged
    assert "mms.css" in html and html.index("mms.css") < html.index("</head>")
    order(html, ["compose", "attachmodel", "mmsfit", "mms", "home"])
    assert not lint_html(html, "/")
    assert "lightbox" not in html                                                      # no thread here
    assert r.headers["Content-Security-Policy"].startswith("default-src 'self'; script-src 'self'")


def test_messages_composer_is_shared_and_sends_one_request(user_client):
    home = (STATIC / "home.js").read_text()
    assert "SGMms.composeOptions(" in home and 'pane: "send-card"' in home
    # several recipients stay ONE request (a `to` list): the server shares the staged files between the jobs
    compose = (STATIC / "compose.js").read_text()
    assert compose.count('SG.api("POST", "/api/v1/messages"') == 1
    mms = (STATIC / "mms.js").read_text()
    assert "c.pane" in mms and "prevSent" in mms and "function discard" in mms


def test_contacts_page_has_the_row_composer(user_client):
    html, r = get(user_client, "/contacts")
    assert 'id="cp-panel"' in html and 'role="dialog"' in html and 'id="cp-number"' in html and 'id="cp-open"' in html
    assert 'id="cp-close"' in html and 'id="mms-attach"' in html and 'id="drop-overlay"' in html and 'id="mms-chips"' in html
    assert re.search(r'<div class="field" id="cp-num-field" hidden>', html)
    assert re.search(r'<section[^>]*id="cp-panel"[^>]* hidden>', html)               # hidden in the markup: no flash on load
    order(html, ["popover", "compose", "attachmodel", "mmsfit", "mms", "contactspage"])
    assert "mms.css" in html
    assert not lint_html(html, "/contacts")
    assert r.headers["Content-Security-Policy"].startswith("default-src 'self'; script-src 'self'")


def test_contacts_page_script_handles_file_drags_only():
    js = (STATIC / "contactspage.js").read_text()
    assert "B.hasFiles(" in js and "B.dropHint(" in js and "aria-live" not in js          # announced through SG.announce (#sg-live)
    assert "SG.announce(B.dropHint" in js and '"cb-attach"' in js
    code = "\n".join(l for l in js.splitlines() if not l.lstrip().startswith("//"))
    assert not re.search(r"innerHTML|insertAdjacentHTML|sessionStorage|localStorage|createObjectURL", code)


def test_conversation_rows_still_accept_file_drops():
    mms = (STATIC / "mms.js").read_text()
    assert 'closest("a.conv-item")' in mms and "c.open(a.getAttribute(\"data-number\"))" in mms
    conv = (STATIC / "conversations.js").read_text()
    assert "list: listEl" in conv and "SGMms.mount(" in conv


def test_message_box_is_a_drop_target_on_all_three_pages(user_client):
    """Task 65: the message box sits in #text-wrap with a hidden drop hint, on Messages, Conversations and Contacts."""
    for path in ("/", "/conversations", "/contacts"):
        html, _ = get(user_client, path)
        assert 'id="text-wrap"' in html and 'id="text-drop"' in html, path
        assert html.index('id="text-wrap"') < html.index('id="text"') < html.index('id="text-drop"'), path
    css = (STATIC / "mms.css").read_text()
    assert ".text-wrap.dropping" in css and "pointer-events: none" in css.split(".drop-hint")[1].split("}")[0]
