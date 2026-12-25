"""Task 67 (final review H1-H3): the composer draft is per conversation / per contact. Page checks; the behaviour itself is
node-tested (js/draftmodel.test.js) and checked in headless Chromium (task-67-shots)."""
from pathlib import Path

from test_icon_lint import lint_html

STATIC = Path(__file__).resolve().parents[2] / "smsgw/web/static"


def get(user_client, path):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_draftmodel_loads_before_mms_on_all_three_composer_pages(user_client):
    for path in ("/", "/conversations", "/contacts"):
        html = get(user_client, path)
        assert html.index("draftmodel.js") < html.index("mms.js"), path
    assert (STATIC / "draftmodel.js").read_text().startswith("// DOM-free")


def test_contacts_composer_has_separate_close_and_discard_controls(user_client):
    html = get(user_client, "/contacts")
    assert 'id="cp-discard"' in html and 'aria-label="Discard this message and its attached files"' in html
    assert 'id="cp-close"' in html and 'aria-label="Close the message panel (your draft is kept)"' in html
    assert "discard attached files" not in html.replace("Discard this message and its attached files", "")
    assert not lint_html(html, "/contacts")


def test_pages_swap_drafts_instead_of_discarding():
    conv = (STATIC / "conversations.js").read_text()
    assert "SGDraft.create" in conv and "SGMms.swap(" in conv
    cp = (STATIC / "contactspage.js").read_text()
    assert 'closeComposer("keep"' in cp and "closeComposer(true" not in cp and 'closeComposer("discard"' in cp
    mms = (STATIC / "mms.js").read_text()
    assert "sameTarget(cur.to, to)" in mms and "pruneExpired" in mms
    compose = (STATIC / "compose.js").read_text()
    assert "opts.extra(to)" in compose
