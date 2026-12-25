"""Task 54: conversations live on their own two-pane page; Messages keeps only the send form."""
import re
from pathlib import Path

from test_icon_lint import lint_html

STATIC = Path(__file__).resolve().parents[2] / "smsgw/web/static"
THREAD = "/conversation/%2B61412345678"


def get(user_client, path):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_conversations_page_has_both_panes_and_no_preselected_number(user_client):
    html = get(user_client, "/conversations")
    assert 'id="conversations"' in html and 'id="conv-empty"' in html and 'id="thread"' in html and 'id="conv-back"' in html
    assert 'data-page="conversations"' in html and "data-number" not in html
    assert 'id="load-earlier"' in html and 'aria-label="Load earlier messages"' in html and 'aria-label="Back to all conversations"' in html
    assert 'id="to"' not in html and "recipientfield.js" not in html          # the recipient is the open thread
    assert not lint_html(html, "/conversations")


def test_conversation_url_renders_the_same_page_with_the_thread_preselected(user_client):
    html = get(user_client, THREAD)
    assert 'data-page="conversations"' in html and 'data-number="+61412345678"' in html
    assert 'id="conversations"' in html and 'id="thread"' in html
    assert not lint_html(html, THREAD)


def test_scripts_load_models_before_the_page_script(user_client):
    html = get(user_client, "/conversations")
    order = [html.index(f"{n}.js") for n in ("contactsmodel", "compose", "threadmodel", "convmodel", "conversations")]
    assert order == sorted(order)


def test_home_keeps_only_the_send_form(user_client):
    html = get(user_client, "/")
    assert 'id="compose"' in html and 'id="sent"' in html
    assert 'id="conversations"' not in html and 'id="conv-empty"' not in html and "<h2>Conversations</h2>" not in html


def test_nav_has_conversations_after_messages(user_client):
    html = get(user_client, "/")
    assert html.index('id="nav-messages"') < html.index('id="nav-conversations"') < html.index('id="nav-devices"')
    assert re.search(r'id="nav-conversations"[^>]*aria-label="Conversations"', html) or 'aria-label="Conversations"' in html


def test_unauthenticated_and_admin_are_kept_out(env):
    app, admin, _ = env
    assert app.test_client().get("/conversations").status_code in (302, 401)
    assert admin.get("/conversations", follow_redirects=False).status_code in (302, 403, 404)


def test_page_script_is_dom_glue_only(user_client):
    js = (STATIC / "conversations.js").read_text()
    code = "\n".join(l for l in js.splitlines() if not l.lstrip().startswith("//"))
    assert not re.search(r"innerHTML|insertAdjacentHTML|localStorage|sessionStorage|console\.|createElement\(\s*[\"']button", code)
    assert "order=desc" in js and "pushState" in js and "popstate" in js
