"""Task 39 security sweep: the expensive or externally visible user endpoints that had no limit get one.

- GET /api/v1/search decrypts up to 5000 messages + 5000 jobs per call: 30 per minute per account
- POST /api/v1/webhooks/<id>/test makes the server send an HTTP request to a user-chosen host: 10 per minute per account
- POST /api/v1/devices/<id>/probe and /resync wake the phone over FCM (Google quota): 10 per minute per device each
"""
import pytest

from contacts.conftest import World


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def _burst(fn, n):
    return [fn().status_code for _ in range(n)]


def test_search_is_rate_limited_per_account(w):
    codes = _burst(lambda: w.client.get("/api/v1/search?q=x"), 31)
    assert codes[:30] == [200] * 30 and codes[30] == 429


def test_webhook_test_is_rate_limited_per_account(w):
    r = w.client.post("/api/v1/webhooks", headers=w.csrf,
                      json={"url": "https://hooks.example.com/a", "events": ["message.received"]})
    hid = r.json["id"]
    codes = _burst(lambda: w.client.post(f"/api/v1/webhooks/{hid}/test", headers=w.csrf), 11)
    assert codes[:10] == [202] * 10 and codes[10] == 429


@pytest.mark.parametrize("action", ["probe", "resync"])
def test_probe_and_resync_are_rate_limited_per_device(w, action):
    d = w.dev.device_id
    codes = _burst(lambda: w.client.post(f"/api/v1/devices/{d}/{action}", headers=w.csrf), 11)
    assert 429 not in codes[:10] and codes[10] == 429
    other = w.more_device("Tablet")                               # another device has its own budget
    assert w.client.post(f"/api/v1/devices/{other.device_id}/{action}", headers=w.csrf).status_code != 429


# ---- request size: every route has a cap (the contacts upload keeps its own 1 MiB) ----
@pytest.mark.parametrize("path", ["/api/v1/device/register", "/api/v1/auth/login", "/api/v1/device/messages",
                                  "/api/v1/messages"])
def test_oversized_bodies_are_refused_with_413(w, path):
    big = b'{"x":"' + b"a" * (9 * 1024 * 1024) + b'"}'
    # /api/v1/messages: with a session (an anonymous call is refused with 401 before any body is read)
    cl, h = (w.client, dict(w.csrf)) if path == "/api/v1/messages" else (w.app.test_client(), {})
    r = cl.post(path, data=big, headers={**h, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_a_full_message_batch_still_fits(w):
    msgs = [{"device_msg_id": f"m{i}", "direction": "in", "address": "+61400111222", "body": "\U0001F600" * 5000,
             "sim_subscription_id": 1, "ts_ms": 1_000_000_000 + i} for i in range(100)]
    r = w.dev.post("/api/v1/device/messages", {"messages": msgs})
    assert r.status_code == 200, r.status_code
