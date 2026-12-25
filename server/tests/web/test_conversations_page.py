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


# ---- Task 56: context menus, unread, stars ----
def test_bulk_delete_panel_and_menu_scripts_are_on_the_page(user_client):
    html = get(user_client, "/conversations")
    assert 'id="convdel-panel"' in html and 'role="alertdialog"' in html and 'aria-label="Yes, delete these messages"' in html
    assert 'aria-label="Cancel, keep the messages"' in html
    order = [html.index(f"/{n}.js") for n in ("convmodel", "menumodel", "menu", "conversations")]
    assert order == sorted(order)
    assert not lint_html(html, "/conversations")


def test_menu_scripts_are_csp_safe_and_use_menu_roles():
    for name in ("menu.js", "menumodel.js"):
        code = "\n".join(l for l in (STATIC / name).read_text().splitlines() if not l.lstrip().startswith("//"))
        assert not re.search(r"innerHTML|insertAdjacentHTML|localStorage|sessionStorage|console\.|createElement\(\s*[\"']button|setAttribute\(\s*[\"']style|cssText", code), name
    js = (STATIC / "menu.js").read_text()
    for needle in ('role: "menu"', 'role: "menuitem"', "ArrowDown", "Escape", "contextmenu", "isOpenKey", "longPress", "pointerdown"):
        assert needle in js, needle


def test_conversation_page_wires_menus_unread_and_stars():
    js = (STATIC / "conversations.js").read_text()
    for needle in ('"conversation.updated"', "Menu.delegate(listEl", "Menu.delegate(threadEl", "/api/v1/conversations/read".split("/")[-1],
                   "M.bulkRequest(address, act, true)", "toggleStar", '"more"'):
        assert needle in js, needle


# ---- Task 60: drag a conversation to the trash, confirms as popovers ----
def test_trash_drop_zone_is_on_the_page_hidden_and_labelled(user_client):
    html = get(user_client, "/conversations")
    m = re.search(r'<div id="conv-trash"[^>]*>(.*?)</div>', html, re.S)
    assert m, "drop zone missing"
    tag = m.group(0)
    assert 'aria-label="Delete all messages in a conversation (drop a conversation here)"' in tag and "hidden" in tag.split(">")[0]
    assert '<use href="#i-trash"/>' in m.group(1) and "<button" not in tag          # icon-only, the existing sprite symbol
    assert "convdel-panel confirm-pop" in html and "msgdel-panel confirm-pop" in html
    order = [html.index(f"/{n}.js") for n in ("popmodel", "dragmodel", "menumodel", "menu", "conversations")]
    assert order == sorted(order)
    assert not lint_html(html, "/conversations")


def test_drag_and_popover_scripts_are_csp_safe_and_carry_only_the_custom_type():
    for name in ("dragmodel.js", "popmodel.js"):
        code = "\n".join(l for l in (STATIC / name).read_text().splitlines() if not l.lstrip().startswith("//"))
        assert not re.search(r"innerHTML|insertAdjacentHTML|localStorage|sessionStorage|console\.|setAttribute\(\s*[\"']style|cssText|document\.|window\.", code), name
    js = (STATIC / "conversations.js").read_text()
    assert "application/x-smsgw-conversation" not in js and "text/plain" not in js and "text/uri-list" not in js   # the type lives in dragmodel.js
    assert "clearData" in js and "D.payload" in js and 'M.parseAction("delete-all")' in js
    assert "text/plain" not in (STATIC / "dragmodel.js").read_text().replace("no text/plain or text/uri-list", "")


# ---- Task 61: live updates ----
def test_new_messages_jump_button_and_live_handlers(user_client):
    html = get(user_client, "/conversations")
    assert 'id="new-msgs"' in html and 'aria-label="New messages, jump to the latest"' in html and 'id="new-msgs-row"' in html
    assert not lint_html(html, "/conversations")
    js = (STATIC / "conversations.js").read_text()
    for ev in ("message.new", "message.updated", "job.updated", "message.deleted", "conversation.updated", "contacts.changed",
               "contacts.synced", "resync"):
        assert f'"{ev}"' in js, ev
    assert "function held()" in js and "Menu.isOpen()" in js          # a redraw waits for an open menu / confirm / drag
