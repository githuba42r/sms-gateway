"""Task 62: Ctrl+Enter sends from both composers; the Contacts delete confirm is a popover (popmodel.js)."""
import re
from pathlib import Path

from test_icon_lint import lint_html

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"


def get(user_client, path):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_sendkey_script_precedes_compose_on_both_composers(user_client):
    for path in ("/", "/conversation/%2B61412345678"):
        html = get(user_client, path)
        assert html.index("/sendkey.js") < html.index("/compose.js")
        btn = re.search(r"<button[^>]*\bid=\"send-btn\"[^>]*>", html).group(0)
        assert 'aria-label="Send message"' in btn          # the accessible name is unchanged; the hint is added by compose.js
        assert not lint_html(html, path)


def test_compose_wires_the_chord_through_the_form_submit():
    js = (STATIC / "compose.js").read_text()
    assert "isSendChord" in js and "requestSubmit" in js and "inflight" in js
    code = "\n".join(l for l in (STATIC / "sendkey.js").read_text().splitlines() if not l.lstrip().startswith("//"))
    assert not re.search(r"innerHTML|localStorage|console\.|document\.|window\.", code)


def test_contacts_delete_confirm_is_a_popover(user_client):
    html = get(user_client, "/contacts")
    assert re.search(r'class="reset-panel confirm-pop" id="cb-delete-panel"', html)
    assert html.index("/popmodel.js") < html.index("/contactspage.js")
    assert not lint_html(html, "/contacts")
    js = (STATIC / "contactspage.js").read_text()
    assert "P.place(" in js and "P.anchorFrom(" in js and "P.isSheet(" in js
