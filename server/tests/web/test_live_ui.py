"""Task 48 web: live-update scripts and the compact pairing panel (templates, static files, lint)."""
import re
from pathlib import Path

from e2e_helpers import user_session

STATIC = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "static"


def _user(env):
    app, _, _ = env
    c = app.test_client()
    user_session(c, "livey")
    return c


def test_live_scripts_load_for_users_only(env):
    app, admin, _ = env
    html = _user(env).get("/devices").get_data(as_text=True)
    assert "events.js" in html and "live.js" in html
    assert html.index("app.js") < html.index("events.js") < html.index("live.js") < html.index("devices.js")
    admin_html = admin.get("/admin/users").get_data(as_text=True)
    assert "live.js" not in admin_html and "events.js" not in admin_html
    assert "live.js" not in app.test_client().get("/login").get_data(as_text=True)


def test_devices_page_has_the_inline_pairing_panel(env):
    html = _user(env).get("/devices").get_data(as_text=True)
    assert 'id="pair-open"' in html and 'href="/devices/pair"' in html        # still a link without JavaScript
    panel = re.search(r'<section id="devpair-panel"[^>]*>', html).group(0)
    assert "hidden" in panel
    status = re.search(r'<p id="devpair-status"[^>]*>', html).group(0)
    assert 'role="status"' in status and 'aria-live="polite"' in status
    for i in ("devpair-qr", "devpair-server", "devpair-code", "devpair-countdown", "devpair-copy-server", "devpair-copy-code",
              "devpair-renew", "devpair-close"):
        assert f'id="{i}"' in html, i
    for s in ("vendor/qrcode.js", "qrdraw.js", "pairmodel.js", "pairpanel.js"):
        assert s in html


def test_pair_page_uses_the_same_panel(env):
    html = _user(env).get("/devices/pair").get_data(as_text=True)
    assert 'id="pair-panel"' in html and 'id="pair-status"' in html and "pairpanel.js" in html
    assert 'id="pair-close"' not in html


def test_web_qr_encodes_qr_text_not_the_json_payload():
    panel = (STATIC / "pairpanel.js").read_text()
    assert "M.qrText(d)" in panel and "payload_json" not in panel
    model = (STATIC / "pairmodel.js").read_text()
    assert "qr_text" in model
    qr = (STATIC / "qrdraw.js").read_text()
    assert 'qrcode(0, "M")' in qr and "MAX_PX = 220" in qr


def test_qr_css_is_small_and_white():
    css = (STATIC / "app.css").read_text()
    rule = re.search(r"^\.qr \{[^}]*\}", css, re.M).group(0)
    assert "background: #fff" in rule and "20rem" not in rule
    assert re.search(r"\.qr svg \{[^}]*max-height: 220px", css)


def test_pages_subscribe_and_poll_slowly():
    devices = (STATIC / "devices.js").read_text()
    assert "SG.poll(load, 15000)" not in devices and "SG.live.pollDue(lastLoad)" in devices   # Task 50: 15 s down / 60 s healthy
    for ev in ("device.paired", "device.updated", "device.removed", "contacts.synced", "resync"):
        assert f'"{ev}"' in devices, ev
    conv = (STATIC / "conversations.js").read_text()      # Task 54: the conversation list and thread live on one page
    assert "SG.poll(load, 5000)" not in conv and '"message.new"' in conv and '"job.updated"' in conv and "SG.live.pollDue(lastLoad)" in conv
    assert '"message.new"' not in (STATIC / "home.js").read_text()
    assert '"job.updated"' in (STATIC / "compose.js").read_text()
    assert "SAFETY_POLL_MS = 60000" in (STATIC / "live.js").read_text()


def test_live_scripts_never_log_to_the_console():
    for name in ("events.js", "live.js", "pairpanel.js", "pairmodel.js", "pairlanding.js"):
        src = (STATIC / name).read_text()
        assert not re.search(r"\bconsole\.\w+\(", src), name
        assert "innerHTML" not in src and "eval(" not in src, name


def test_event_names_match_the_server():
    import smsgw.api.v1_events  # noqa: F401  (the endpoint exists)
    server = "".join((Path(__file__).resolve().parents[2] / "smsgw" / f).read_text()
                     for f in ("pairing.py", "devices.py", "contacts.py", "messages.py", "live.py"))
    for ev in ("device.paired", "device.updated", "device.removed", "pairing.expired", "contacts.synced", "message.new",
               "job.updated"):
        assert f'"{ev}"' in server, ev


def test_pairing_panel_shows_and_copies_the_host_only(env):
    """Task 50: the app's "Server host" field takes host[:port]; the panel shows exactly that (the QR keeps the full URL)."""
    html = _user(env).get("/devices").get_data(as_text=True)
    assert "<dt>Server host</dt>" in html and "Server address" not in html
    assert 'aria-label="Copy the server host"' in html
    js = (STATIC / "pairpanel.js").read_text()
    assert "server: M.hostOf(d.server_url" in js and "SGQr.draw(qrBox, M.qrText(d))" in js
    assert '"/api/v1/pairing/" + encodeURIComponent(id)' in js and "M.watch(" in js


def test_pair_landing_shows_the_host_only(env):
    html = env[0].test_client().get("/pair").get_data(as_text=True)
    assert "<dt>Server host</dt>" in html
    m = re.search(r'<code id="landing-server">([^<]*)</code>', html)
    assert m and "://" not in m.group(1) and not m.group(1).endswith("/"), html
