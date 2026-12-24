"""Task 43: the Devices page removes a device only through the in-page confirm panel."""
import re

from test_icon_lint import STATIC, TEMPLATES, VISIBLE_TEXT_ALLOWED_REASONS, lint_html


def page(user_client, path="/devices"):
    c, _ = user_client
    r = c.get(path)
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_devices_page_has_the_remove_panel(user_client):
    html = page(user_client)
    assert 'id="device-remove-reset-panel"' in html and 'role="group"' in html
    assert 'type="checkbox" id="device-remove-reset-ack"' in html and "I understand" in html
    assert 'id="device-remove-reset-confirm"' in html and 'id="device-remove-reset-cancel"' in html
    assert re.search(r'id="device-remove-reset-confirm"[^>]*\bdisabled\b', html)          # needs the tick
    assert re.search(r'id="device-remove-reset-panel"[^>]*\bhidden\b', html)
    assert 'aria-label="Cancel, keep the device"' in html
    assert not lint_html(html, "/devices")


def test_scripts_load_in_order_without_inline_code(user_client):
    html = page(user_client)
    order = [html.index(f"{n}.js") for n in ("fcmlogic", "devicesmodel", "deviceremove", "devices")]
    assert order == sorted(order)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert not re.search(r"\sstyle\s*=|\son(click|input|change)\s*=", html)


def test_remove_confirm_matches_the_lint_pattern_and_allow_list_is_unchanged():
    t = (TEMPLATES / "_device_remove.html").read_text()
    assert 'prefix ~ "-reset-confirm"' in t and 'kind="danger-solid"' in t
    assert not [k for k in VISIBLE_TEXT_ALLOWED_REASONS if "remove" in k or "device" in k]


def test_devices_js_never_calls_window_confirm_or_deletes_without_the_panel():
    js = (STATIC / "devices.js").read_text()
    assert "window.confirm" not in js and "confirm(" not in js.replace("remove.open", "")
    assert '"DELETE", "/api/v1/devices/" + d.id' not in js            # the DELETE lives behind the panel (deviceremove.js)
    assert "remove.open" in js
    assert "Unpair" not in js


def test_remove_button_is_icon_only_with_a_unique_name_per_device():
    js = (STATIC / "devices.js").read_text()
    assert re.search(r'act\("(unlink|trash)", "Remove " \+ (SG\.clean\(d\.name\)|name)', js)


def test_deviceremove_js_rules():
    src = (STATIC / "deviceremove.js").read_text()
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("//"))
    assert not re.search(r"localStorage|sessionStorage|indexedDB|document\.cookie", code, re.I)
    assert not re.search(r"innerHTML|insertAdjacentHTML|outerHTML|cssText|createElement\(\s*[\"']button", code)
    assert "Escape" in code and "restoreFocus" in code and "removeRequest" in code
