"""Task 63: green confirmation messages go after 15 s and have a close button (toastmodel.js + SG.toast in app.js)."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"
CSS = (STATIC / "app.css").read_text()


def test_toast_model_loads_before_app_js_on_signed_in_and_public_pages(user_client):
    c, _ = user_client
    for path in ("/", "/devices", "/contacts"):
        html = c.get(path).get_data(as_text=True)
        assert html.index("/toastmodel.js") < html.index("/app.js"), path
        assert 'id="flash"' in html and 'role="status"' in html


def test_toast_model_loads_on_the_login_page(env):
    _, _, _ = env
    html = env[0].test_client().get("/login").get_data(as_text=True)
    assert html.index("/toastmodel.js") < html.index("/app.js")


def test_toast_model_is_dom_free():
    code = "\n".join(l for l in (STATIC / "toastmodel.js").read_text().splitlines() if not l.lstrip().startswith("//"))
    assert not re.search(r"innerHTML|document\.|localStorage|console\.", code)
    assert "15000" in code


def test_flash_ok_gets_the_toast_and_errors_do_not():
    js = (STATIC / "app.js").read_text()
    assert 'kind === "ok"' in js and "toastAttach(p" in js
    assert 'label: "Dismiss message"' in js and 'icon: "x"' in js
    assert "toast: toast" in js and "setDuration" in js
    assert js.index("_toast.cancel()") < js.index('el("p", { class: "flash "')    # an older message's timer is cancelled first


def test_pairing_panel_keeps_its_own_30s_timing():
    js = (STATIC / "pairpanel.js").read_text()
    assert "toast" not in js.lower()


def test_css_fades_and_respects_reduced_motion():
    assert ".toast.toast-leaving { opacity: 0; }" in CSS and "transition: opacity .4s" in CSS
    assert re.search(r"prefers-reduced-motion: reduce\) \{ \.toast \{ transition: none; \} \}", CSS)
    assert ".toast-close" in CSS


def test_devices_and_contacts_notes_use_the_toast():
    assert "SG.toast.show(" in (STATIC / "devices.js").read_text()
    assert "SG.toast.show(" in (STATIC / "recipientfield.js").read_text()
