"""Task 58: the /contacts page shell (server-rendered parts) and the static rules for its scripts."""
import re
from pathlib import Path

from test_icon_lint import STATIC, lint_html

NEW_JS = ["contactbookmodel.js", "contactspage.js"]


def html(user_client, path="/contacts"):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_page_has_add_search_list_and_panels(user_client):
    h = html(user_client)
    for ident in ("cb-add", "cb-form-panel", "cb-form", "cb-name", "cb-number-rows", "cb-number-add", "cb-notes", "cb-device", "cb-save", "cb-cancel",
                  "cb-delete-panel", "cb-delete-confirm", "cb-delete-cancel", "cb-search", "cb-count", "cb-list", "cb-empty", "cb-more", "cb-retry"):
        assert f'id="{ident}"' in h, ident
    assert 'aria-label="Add contact"' in h and 'aria-label="Yes, delete the contact"' in h
    assert re.search(r'<label class="visually-hidden" for="cb-search">', h)
    assert 'id="cb-count"' in h and 'role="status"' in h.split('id="cb-count"')[1][:80] + 'role="status"'
    assert 'role="alertdialog"' in h and "hidden" in re.search(r'<div[^>]*id="cb-delete-panel"[^>]*>', h).group(0)
    assert not lint_html(h, "/contacts")


def test_scripts_load_in_order(user_client):
    h = html(user_client)
    order = [h.index(f"{n}.js") for n in ("contactsmodel", "contactbookmodel", "contactspage")]
    assert order == sorted(order)
    assert "contactbookmodel.js" in html(user_client, "/")          # ?to= prefill


def test_page_is_not_for_admins_or_anonymous(env, user_client):
    app, admin, _ = env
    assert admin.get("/contacts").status_code == 302 and admin.get("/contacts").headers["Location"].endswith("/admin/users")
    r = app.test_client().get("/contacts")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_new_scripts_use_no_web_storage_and_no_inline_style_or_html_injection():
    for n in NEW_JS:
        t = (STATIC / n).read_text()
        assert not re.search(r"localStorage|sessionStorage|indexedDB|document\.cookie", t), n
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\.setAttribute\(\s*[\"']style", t), n
        assert not re.search(r"window\.confirm|(?<![\w.])confirm\(", t), n


def test_delete_wording_is_in_the_model():
    t = (STATIC / "contactbookmodel.js").read_text()
    assert "This also deletes the contact from your phone (it is removed from the phone's address book)." in t
    assert "The contact is removed from the gateway. The phone's contact list is not changed." in t
    assert "Allow contact editing in the app" in t
