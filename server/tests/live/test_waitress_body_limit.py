"""Task 66 (M2): waitress (configured exactly as ``python -m smsgw`` does) refuses a body above the largest legitimate one
with 413 while reading it, before the app, its caps or its auth run; a legitimate 8 MiB body still reaches the app."""
import dataclasses
import socket
import threading
import time

import pytest

from smsgw.__main__ import BODY_MARGIN_BYTES, make_server, max_request_body_bytes
from smsgw.api.v1_device import MAX_UPLOAD_BYTES

from .conftest import LiveWorld

MIB = 1024 * 1024


@pytest.fixture
def served(tmp_path):
    w = LiveWorld(tmp_path)
    srv = make_server(w.app, w.ns.services.settings, host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    yield w, srv
    w.hub.close_all()
    srv.close()


def _head(method, path, extra):
    return (f"{method} {path} HTTP/1.1\r\nHost: sms.example.com\r\nContent-Type: application/octet-stream\r\n"
            f"{extra}Connection: close\r\n\r\n").encode()


def _response(sock, timeout=10.0) -> bytes:
    sock.settimeout(timeout)
    buf = b""
    while True:
        try:
            chunk = sock.recv(65536)
        except (ConnectionResetError, socket.timeout):
            break
        if not chunk:
            break
        buf += chunk
    return buf


def _send_body(sock, body_len, chunk=256 * 1024) -> int:
    """Writes up to body_len bytes; returns how many were accepted before the server closed the connection."""
    sent = 0
    block = b"x" * chunk
    try:
        while sent < body_len:
            n = min(chunk, body_len - sent)
            sock.sendall(block[:n])
            sent += n
    except (BrokenPipeError, ConnectionResetError):
        pass
    return sent


def test_cap_is_the_largest_legitimate_body_plus_margin(served):
    w, srv = served
    st = w.ns.services.settings
    cap = max_request_body_bytes(st)
    assert cap == max(MAX_UPLOAD_BYTES, st.mms_max_part_bytes, st.mms_max_attachment_bytes) + BODY_MARGIN_BYTES
    assert cap == 8 * MIB + 64 * 1024                      # defaults: device upload and part PUT, 8 MiB each
    assert srv.adj.max_request_body_size == cap            # what waitress enforces (default would be 1 GiB)


def test_cap_follows_raised_mms_limits(served):
    w, _ = served
    st = dataclasses.replace(w.ns.services.settings, mms_max_part_bytes=20 * MIB)
    assert max_request_body_bytes(st) == 20 * MIB + BODY_MARGIN_BYTES
    st = dataclasses.replace(w.ns.services.settings, mms_max_attachment_bytes=12 * MIB)
    assert max_request_body_bytes(st) == 12 * MIB + BODY_MARGIN_BYTES


def test_oversize_content_length_is_refused_before_any_body_byte(served):
    w, srv = served
    cap = srv.adj.max_request_body_size
    s = socket.create_connection(("127.0.0.1", srv.effective_port), timeout=5)
    s.sendall(_head("POST", "/api/v1/device/messages", f"Content-Length: {1024 * MIB}\r\n"))   # 1 GiB announced, none sent
    t = time.monotonic()
    resp = _response(s)
    assert resp.startswith(b"HTTP/1.1 413"), resp[:200]
    assert b"exceeds max_body" in resp                     # waitress's own answer, not the app's JSON
    assert time.monotonic() - t < 5
    s.close()
    assert cap < 1024 * MIB


def test_oversize_chunked_body_is_refused_at_the_cap(served):
    w, srv = served
    cap = srv.adj.max_request_body_size
    s = socket.create_connection(("127.0.0.1", srv.effective_port), timeout=10)
    s.sendall(_head("PUT", "/api/v1/device/messages/m1/parts/p1", "Transfer-Encoding: chunked\r\n"))
    piece = 64 * 1024
    frame = f"{piece:x}\r\n".encode() + b"x" * piece + b"\r\n"
    sent, resp = 0, b""
    s.settimeout(0.05)
    try:
        while sent < 64 * MIB:                             # a client that never stops
            s.sendall(frame)
            sent += piece
            try:
                resp = s.recv(65536)
                if resp:
                    break
            except socket.timeout:
                pass
    except (BrokenPipeError, ConnectionResetError):
        pass
    resp += _response(s, timeout=5)
    s.close()
    assert resp.startswith(b"HTTP/1.1 413"), resp[:200]
    # refused once the body passed the cap: the client got the 413 long before it could push 64 MiB (allow for the
    # socket buffers in flight between the two ends)
    assert sent < cap + 8 * MIB, (sent, cap)


@pytest.mark.parametrize("method,path", [("POST", "/api/v1/device/messages"),
                                         ("PUT", "/api/v1/device/messages/m1/parts/p1")])
def test_a_legitimate_8_mib_body_still_reaches_the_app(served, method, path):
    w, srv = served
    size = 8 * MIB
    s = socket.create_connection(("127.0.0.1", srv.effective_port), timeout=10)
    s.sendall(_head(method, path, f"Content-Length: {size}\r\n"))
    assert _send_body(s, size) == size
    resp = _response(s)
    s.close()
    status = resp.split(b"\r\n", 1)[0]
    assert b"413" not in status, resp[:300]
    assert b"exceeds max_body" not in resp
    assert b"application/json" in resp.split(b"\r\n\r\n", 1)[0]      # the app answered (unauthenticated: 401)
