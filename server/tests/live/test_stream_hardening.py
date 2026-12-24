"""Task 50: the live-update stream hardened for intermediaries (Cloudflare Tunnel, nginx, ...) and observable in the log.

* the greeting (retry + a ~2 KB comment pad + a first ``ping``) is ONE chunk, so it is written and flushed at once and
  pushes any proxy past a small buffering threshold;
* a named ``event: ping`` (data ``{}``, no id) every ``keepalive_s`` while idle: EventSource cannot see comments, the web
  app uses pings to know the stream is healthy;
* headers: ``text/event-stream; charset=utf-8``, ``no-cache, no-store, no-transform``, no Content-Length;
* INFO lines when a stream opens and closes (short account id, user-agent family, resumed?, duration, events, reason).
"""
import logging
import time

import pytest

from smsgw.api.v1_events import ua_family
from smsgw.config import load_settings

from .conftest import Sse

LOGGER = "smsgw.api.v1_events"
CHROME = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _first_chunk(r) -> str:
    chunk = next(iter(r.response))
    return chunk.decode() if isinstance(chunk, bytes) else chunk


def test_headers(lw):
    r = lw.open()
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "text/event-stream; charset=utf-8"
    cc = [p.strip() for p in r.headers["Cache-Control"].split(",")]
    assert {"no-cache", "no-store", "no-transform"} <= set(cc)
    assert "Content-Length" not in r.headers
    assert r.headers["X-Accel-Buffering"] == "no"
    r.close()


def test_greeting_is_one_chunk_with_retry_padding_and_a_first_ping(lw):
    r = lw.open()
    first = _first_chunk(r)
    assert first.startswith("retry: 3000\n")
    pad = [ln for ln in first.split("\n") if ln.startswith(":") and len(ln) >= 2048]
    assert pad, "a >= 2 KB comment line pads the greeting"
    assert 2048 <= len(first) <= 4096
    assert "event: ping\ndata: {}\n\n" in first
    assert first.endswith("\n\n")
    r.close()


def test_ping_event_every_keepalive_without_id(lw):
    s = lw.stream()
    assert s.until(lambda s: len(s.events("ping")) >= 3, 3.0), s.raw[-300:]
    for f in s.events("ping"):
        assert f["data"] == {} and f["id"] is None
    assert not s.events(), "pings are not page events"
    s.close()


def test_pings_do_not_disturb_resume_ids(lw):
    s = lw.stream()
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 40})
    ev = s.wait_event("device.updated")
    assert s.until(lambda s: len(s.events("ping")) >= 2, 2.0)
    assert [f["id"] for f in s.frames if f["id"]] == [ev["id"]]
    s.close()


BASE = {"PUBLIC_URL": "https://sms.example.com", "MASTER_KEY_FILE": "/k/m", "SERVER_KEY_FILE": "/k/s"}


def test_keepalive_setting_default_and_env():
    st = load_settings(BASE)
    assert st.sse_keepalive_s == 10 and st.sse_max_stream_s == 1800
    st = load_settings({**BASE, "SSE_KEEPALIVE_S": "5", "SSE_MAX_STREAM_S": "0"})
    assert st.sse_keepalive_s == 5 and st.sse_max_stream_s == 0


@pytest.mark.parametrize("env", [{"SSE_KEEPALIVE_S": "0"}, {"SSE_KEEPALIVE_S": "26"}, {"SSE_MAX_STREAM_S": "-1"}])
def test_bad_keepalive_settings_are_refused(env):
    with pytest.raises(ValueError):
        load_settings({**BASE, **env})


def test_app_hub_uses_the_settings(tmp_path):
    from contacts.conftest import World
    w = World(tmp_path, settings={"sse_keepalive_s": 7, "sse_max_stream_s": 99})
    assert w.ns.live.keepalive_s == 7 and w.ns.live.max_age_s == 99


def test_ua_family():
    assert ua_family(CHROME) == "chrome"
    assert ua_family("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0") == "firefox"
    assert ua_family("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                     "Version/18.1 Safari/605.1.15") == "safari"
    assert ua_family(CHROME + " Edg/131.0.0.0") == "edge"
    assert ua_family("curl/8.11.0") == "curl"
    assert ua_family("") == "none"
    assert ua_family("weird thing") == "other"


def _wait_log(caplog, needle, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        hits = [r.getMessage() for r in caplog.records if r.name == LOGGER and needle in r.getMessage()]
        if hits:
            return hits[-1]
        time.sleep(0.02)
    raise AssertionError(f"no log line with {needle!r}: {[r.getMessage() for r in caplog.records]}")


def test_open_and_close_are_logged_without_secrets(lw, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    acct = lw.app.extensions["smsgw"].repos.accounts.by_username("alice")
    r = lw.open(headers={"User-Agent": CHROME})
    s = Sse(r)
    assert s.until(lambda s: s.frames)
    opened = _wait_log(caplog, "live stream opened")
    assert f"account={acct.id[:8]}" in opened and acct.id not in opened
    assert "ua=chrome" in opened and "resumed=no" in opened
    lw.dev.post("/api/v1/device/heartbeat", {"battery": 41})
    s.wait_event("device.updated")
    s.close()
    closed = _wait_log(caplog, "live stream closed")
    assert f"account={acct.id[:8]}" in closed and "reason=client_disconnect" in closed
    assert "events=1" in closed and "duration=" in closed
    cookie = lw.client.get_cookie("session").value
    for rec in caplog.records:
        assert cookie not in rec.getMessage() and "Mozilla" not in rec.getMessage()


def test_resumed_flag(lw, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    r = lw.open(headers={"Last-Event-ID": lw.hub.current_id()})
    Sse(r).until(lambda s: s.frames)
    assert "resumed=yes" in _wait_log(caplog, "live stream opened")
    r.close()


def test_close_reason_account_blocked(lw, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    s = lw.stream()
    acct = lw.app.extensions["smsgw"].repos.accounts.by_username("alice")
    lw.app.extensions["smsgw"].repos.accounts.set_status(acct.id, "blocked")
    assert s.ended(3.0)
    assert "reason=account_blocked" in _wait_log(caplog, "live stream closed")


def test_close_reason_shutdown(lw, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    s = lw.stream()
    lw.hub.close_all()
    assert s.ended(3.0)
    assert "reason=shutdown" in _wait_log(caplog, "live stream closed")


def test_close_reason_server_cap(lw, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    lw.hub.max_age_s = 0.3
    s = lw.stream()
    assert s.ended(3.0)
    assert "reason=server_cap" in _wait_log(caplog, "live stream closed")


def test_closed_logged_once(lw, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    s = lw.stream()
    s.close()
    _wait_log(caplog, "live stream closed")
    time.sleep(0.2)
    assert len([r for r in caplog.records if "live stream closed" in r.getMessage()]) == 1
