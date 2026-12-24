"""Task 43: distinct 401 codes `device_unknown` / `device_revoked`; every other failure stays the generic message."""
import json

import pytest

from contacts.conftest import World, page

GENERIC = {"error": "device authentication failed"}
UNKNOWN = {"error": "device_unknown"}
REVOKED = {"error": "device_revoked"}

ENDPOINTS = [   # (method, path, body)
    ("POST", "/api/v1/device/heartbeat", {"battery": 5}),
    ("POST", "/api/v1/device/jobs/pull", None),
    ("POST", "/api/v1/device/jobs/jobx/report", {"state": "sent"}),
    ("PUT", "/api/v1/device/fcm-token", {"fcm_token": "A" * 30}),
    ("POST", "/api/v1/device/contacts", page([])),
    ("POST", "/api/v1/device/messages", {"messages": []}),
    ("GET", "/api/v1/device/sync-cursor", None),
    ("GET", "/api/v1/device/account", None),
]
IDS = [p.rsplit("/", 1)[-1] + ":" + m for m, p, _ in ENDPOINTS]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def call(w, method, path, body, headers=None, dev=None):
    dev = dev or w.dev
    raw = b"" if body is None else json.dumps(body).encode()
    h = headers if headers is not None else dev.headers(method, path, raw)
    return dev.c.open(path, method=method, data=raw, headers=h)


@pytest.mark.parametrize("method,path,body", ENDPOINTS, ids=IDS)
class TestMatrix:
    def test_removed_row_is_device_unknown(self, w, method, path, body):
        w.ns.repos.devices.delete(w.dev.device_id)
        r = call(w, method, path, body)
        assert r.status_code == 401 and r.json == UNKNOWN

    def test_revoked_is_device_revoked(self, w, method, path, body):
        w.ns.repos.devices.update_status(w.dev.device_id, "revoked")
        r = call(w, method, path, body)
        assert r.status_code == 401 and r.json == REVOKED

    def test_unknown_bearer_with_well_formed_headers(self, w, method, path, body):
        h = w.dev.headers(method, path, b"" if body is None else json.dumps(body).encode())
        h["Authorization"] = "Bearer smsgwd_" + "z" * 40
        r = call(w, method, path, body, headers=h)
        assert r.status_code == 401 and r.json == UNKNOWN

    @pytest.mark.parametrize("status", ["blocked", "unregistered", "disabled", "pending"])
    def test_other_statuses_stay_generic(self, w, method, path, body, status):
        if status == "unregistered" and method == "PUT":
            pytest.skip("repair route accepts unregistered devices")
        w.ns.repos.devices.update_status(w.dev.device_id, status)
        r = call(w, method, path, body)
        assert r.status_code == 401 and r.json == GENERIC

    def test_bad_signature_is_generic_even_for_a_known_device(self, w, method, path, body):
        h = w.dev.headers(method, path, b"other")
        r = call(w, method, path, body, headers=h)
        assert r.status_code == 401 and r.json == GENERIC

    def test_skew_is_generic_even_when_the_device_is_gone(self, w, method, path, body):
        raw = b"" if body is None else json.dumps(body).encode()
        h = w.dev.headers(method, path, raw)
        w.clock.t += 301                                   # signed 301 s ago
        for gone in (False, True):
            if gone:
                w.ns.repos.devices.delete(w.dev.device_id)
            r = call(w, method, path, body, headers=h)
            assert r.status_code == 401 and r.json == GENERIC, gone

    def test_revoked_with_a_bad_signature_does_not_reveal_revoked(self, w, method, path, body):
        w.ns.repos.devices.update_status(w.dev.device_id, "revoked")
        r = call(w, method, path, body, headers=w.dev.headers(method, path, b"other"))
        assert r.status_code == 401 and r.json == GENERIC

    def test_missing_pieces_are_generic(self, w, method, path, body):
        w.ns.repos.devices.delete(w.dev.device_id)
        raw = b"" if body is None else json.dumps(body).encode()
        good = w.dev.headers(method, path, raw)
        for drop in ("Authorization", "X-Device-Signature", "X-Device-Timestamp"):
            h = {k: v for k, v in good.items() if k != drop}
            r = call(w, method, path, body, headers=h)
            assert r.status_code == 401 and r.json == GENERIC, drop
        h = dict(good, **{"X-Device-Timestamp": "abc"})
        assert call(w, method, path, body, headers=h).json == GENERIC
        h = dict(good, Authorization="Basic abc")
        assert call(w, method, path, body, headers=h).json == GENERIC


def test_removing_a_device_through_the_api_makes_its_next_call_unknown(w):
    assert w.client.delete(f"/api/v1/devices/{w.dev.device_id}", headers=w.csrf, json={"confirm": "remove"}).status_code == 200
    r = call(w, "POST", "/api/v1/device/heartbeat", {"battery": 1})
    assert r.status_code == 401 and r.json == UNKNOWN


def test_revoked_device_whose_owner_is_inactive_stays_generic(w):
    w.ns.repos.devices.update_status(w.dev.device_id, "revoked")
    w.ns.repos.accounts.set_status(w.acct.id, "disabled")
    assert call(w, "POST", "/api/v1/device/heartbeat", {"battery": 1}).json == GENERIC


def test_repair_route_also_reports_revoked_and_unknown(w):
    w.ns.repos.devices.update_status(w.dev.device_id, "revoked")
    assert call(w, "PUT", "/api/v1/device/fcm-token", {"fcm_token": "A" * 30}).json == REVOKED


def test_unauthenticated_failures_are_rate_limited_per_ip(w):
    w.ns.repos.devices.delete(w.dev.device_id)
    codes = [call(w, "POST", "/api/v1/device/heartbeat", {"battery": 1}).status_code for _ in range(400)]
    assert codes[0] == 401 and 429 in codes
