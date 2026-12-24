"""Compact pairing QR (Task 48): the QR text is only `https://<host>/pair#code=<CODE>`; GET /pair is a tiny public page."""
import json
import re

import pytest

from e2e_helpers import DeviceClient, make_app, user_session
from jobs.conftest import Clock
from smsgw.api.web import CSP
from smsgw.pairing import CODE_ALPHABET, pair_url


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    app, _, _ = make_app(tmp_path, clock, settings={"signup_requires_approval": False})
    c = app.test_client()
    return app, c, user_session(c), clock


def test_qr_text_is_the_short_pair_url(env):
    app, c, csrf, _ = env
    r = c.post("/api/v1/devices/pair", headers=csrf).json
    assert re.fullmatch(r"https://sms\.example\.com/pair#code=[" + CODE_ALPHABET + "]{8}", r["qr_text"]), r["qr_text"]
    assert r["qr_text"].endswith("#code=" + r["code"])
    assert len(r["qr_text"]) < 120
    # existing fields stay for older clients
    assert set(r) >= {"token", "code", "payload_json", "expires", "qr_text", "pairing_id", "server_url"}
    assert json.loads(r["payload_json"])["token"] == r["token"]
    assert r["server_url"] == "https://sms.example.com"
    assert re.fullmatch(r"[0-9a-f]{32}", r["pairing_id"])


def test_the_code_from_the_qr_registers(env):
    app, c, csrf, clock = env
    qr = c.post("/api/v1/devices/pair", headers=csrf).json["qr_text"]
    code = qr.split("#code=", 1)[1]
    dev = DeviceClient(app.test_client(), clock)
    assert dev.register(code).status_code == 201


@pytest.mark.parametrize("public,expected", [
    ("https://sms.example.com", "https://sms.example.com/pair#code=ABCDEFGH"),
    ("https://sms.example.com/", "https://sms.example.com/pair#code=ABCDEFGH"),
    ("https://sms.example.com:8443", "https://sms.example.com:8443/pair#code=ABCDEFGH"),
    ("http://10.0.0.5:8080", "http://10.0.0.5:8080/pair#code=ABCDEFGH"),
    ("HTTPS://SMS.Example.com", "https://sms.example.com/pair#code=ABCDEFGH"),
])
def test_pair_url_forms(public, expected):
    assert pair_url(public, "ABCDEFGH") == expected


def test_typical_long_host_still_short():
    url = pair_url("https://sms-gateway.some-long-company-name.example.com.au:8443", "ABCDEFGH")
    assert len(url) < 120


def test_pair_page_is_public_static_and_noindex(env):
    app, _, _, _ = env
    anon = app.test_client()
    r = anon.get("/pair")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert r.headers["Content-Security-Policy"] == CSP
    assert "noindex" in r.headers.get("X-Robots-Tag", "")
    assert '<meta name="robots" content="noindex' in html
    assert "Open the SMS Gateway app and scan this code" in html
    assert '<code id="landing-server">sms.example.com</code>' in html   # Task 50: host only, as the app takes it
    assert "<style" not in html and " style=" not in html
    assert not re.search(r"<script(?![^>]*\bsrc=)", html), "inline script"
    assert "onclick" not in html
    # the server never sees the fragment; query strings are ignored, never echoed
    assert "EVILCODE" not in anon.get("/pair?code=EVILCODE").get_data(as_text=True)


def test_pair_page_needs_no_login_even_when_signed_in(env):
    app, c, _, _ = env
    assert c.get("/pair").status_code == 200
