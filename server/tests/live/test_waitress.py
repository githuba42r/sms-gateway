"""SSE under the real server (waitress, configured exactly as ``python -m smsgw`` does): a full set of streams must not
starve normal requests, events must be flushed immediately, the cap answers 429 and a dropped client frees its thread."""
import socket
import threading
import time
import urllib.request

import pytest

from smsgw.__main__ import make_server

from .conftest import LiveWorld


def _open_stream(port, token, last_id=None):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    extra = f"Last-Event-ID: {last_id}\r\n" if last_id else ""
    s.sendall((f"GET /api/v1/events HTTP/1.1\r\nHost: sms.example.com\r\nAuthorization: Bearer {token}\r\n"
               f"Accept: text/event-stream\r\n{extra}\r\n").encode())
    return s


def _read_until(sock, needle: bytes, timeout=5.0) -> bytes:
    sock.settimeout(0.2)
    buf, end = b"", time.monotonic() + timeout
    while needle not in buf and time.monotonic() < end:
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            continue
        if not chunk:
            break
        buf += chunk
    return buf


def _get(port, path, token, timeout=3.0):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Authorization": f"Bearer {token}"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), time.monotonic() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.monotonic() - t


@pytest.fixture
def served(tmp_path):
    w = LiveWorld(tmp_path, settings={"sse_max_streams_per_account": 16, "sse_max_streams_per_ip": 16,
                                      "sse_reserved_streams": 0})
    w.hub.keepalive_s, w.hub.tick_s = 1.0, 0.1
    assert w.app.extensions["smsgw"].live.max_streams == 16
    srv = make_server(w.app, w.ns.services.settings, host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    raw = w.token(["read", "send"])["Authorization"][7:]
    yield w, srv.effective_port, raw
    w.hub.close_all()
    srv.close()


def test_defaults_leave_spare_threads(served):
    w, _, _ = served
    st = w.ns.services.settings
    assert st.waitress_threads == 32 and st.sse_max_streams == 16
    assert st.waitress_threads - st.sse_max_streams >= 8


def test_full_set_of_streams_does_not_starve_normal_requests(served):
    w, port, tok = served
    socks = [_open_stream(port, tok) for _ in range(16)]
    try:
        for s in socks:
            assert b"retry: 3000" in _read_until(s, b"retry: 3000")
        assert w.hub.stream_count() == 16
        # every normal endpoint still answers promptly
        for path in ("/healthz", "/api/v1/devices", "/api/v1/conversations"):
            status, _, took = _get(port, path, tok)
            assert status == 200 and took < 2.0, (path, status, took)
        # the 17th stream is refused, not queued behind the others
        status, body, took = _get(port, "/api/v1/events", tok)
        assert status == 429 and b"too_many_streams" in body and took < 2.0
        # events are flushed through waitress at once
        w.dev.post("/api/v1/device/heartbeat", {"battery": 64})
        got = _read_until(socks[0], b"event: device.updated", 3.0)
        assert b"event: device.updated" in got and b'"battery":64' in got
    finally:
        for s in socks:
            s.close()
    # dropped clients free their stream (and the worker thread) quickly
    end = time.monotonic() + 6
    while w.hub.stream_count() and time.monotonic() < end:
        time.sleep(0.1)
    assert w.hub.stream_count() == 0
    status, _, _ = _get(port, "/healthz", tok)
    assert status == 200


def test_keepalive_arrives_over_the_wire(served):
    _, port, tok = served
    s = _open_stream(port, tok)
    try:
        assert b": keepalive" in _read_until(s, b": keepalive", 4.0)
    finally:
        s.close()


def test_greeting_with_padding_and_first_ping_arrives_at_once(served):
    """Task 50: the whole ~2 KB greeting, ending in a ping, is on the wire well before the first keepalive is due."""
    w, port, tok = served
    w.hub.keepalive_s = 30.0
    s = _open_stream(port, tok)
    t = time.monotonic()
    buf = _read_until(s, b"event: ping\ndata: {}\n\n", timeout=3.0)
    took = time.monotonic() - t
    s.close()
    head, _, body = buf.partition(b"\r\n\r\n")
    assert b"event: ping" in body and took < 1.0, (took, buf[:200])
    assert b"Content-Type: text/event-stream; charset=utf-8" in head
    assert b"Content-Length" not in head and b"Transfer-Encoding: chunked" in head
    assert len(body) >= 2048
