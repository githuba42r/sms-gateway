"""Task 49: the send guard markup on the compose pages (server-rendered part) and its script wiring."""
import re

from test_icon_lint import lint_html


def get(user_client, path):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def tag(html, ident):
    m = re.search(r"<(\w+)\b[^>]*\bid=\"" + re.escape(ident) + r"\"[^>]*>", html)
    assert m, ident
    return m.group(0)


def test_guard_markup_on_home_and_conversation(user_client):
    for path in ("/", "/conversation/%2B61412345678"):
        html = get(user_client, path)
        g = tag(html, "send-guard")
        assert 'role="status"' in g and "hidden" in g
        assert 'id="send-guard-text"' in html
        link = tag(html, "send-guard-link")
        assert 'href="/devices"' in link and 'aria-label="Open Devices"' in link
        assert 'id="send-btn"' in html and 'type="submit"' in tag(html, "send-btn")
        assert html.index("composeguard.js") < html.index("compose.js")
        assert not lint_html(html, path)
        assert not re.search(r"\sstyle\s*=", html)


def test_recipient_field_is_not_disabled_by_the_guard(user_client):
    html = get(user_client, "/")
    assert "disabled" not in tag(html, "to") and "readonly" not in tag(html, "to")
    assert "disabled" not in tag(html, "text")
