"""Task 36: PUT /api/v1/device/fcm-token (repair path that accepts `unregistered` devices)."""
import json

import pytest

from .conftest import auth

URL = "/api/v1/device/fcm-token"
NEW = "n" * 40


def put(client, dsign, token=NEW, raw=None, **kw):
    raw = raw if raw is not None else json.dumps({"fcm_token": token}).encode()
    return client.put(URL, data=raw, headers=dsign(URL, raw, method="PUT", **kw))


def audits(services):
    return [e for e in services.repos.audit.list() if e.action == "device.fcm_token.update"]


def test_updates_token_and_never_echoes_it(client, dsign, repos, device, services):
    r = put(client, dsign)
    assert r.status_code == 200
    assert r.json["ok"] is True and r.json["status"] in ("online", "stale")
    assert NEW not in r.get_data(as_text=True)
    assert repos.devices.get(device.id).fcm_token == NEW
    (a,) = audits(services)
    assert a.target_id == device.id and "changed=true" in a.detail and NEW not in repr(a)


def test_idempotent_when_unchanged_no_audit(client, dsign, repos, device, services):
    assert put(client, dsign).status_code == 200
    assert put(client, dsign).status_code == 200
    assert len(audits(services)) == 1


def test_unregistered_device_is_repaired(client, dsign, repos, device, services):
    repos.devices.update_status(device.id, "unregistered")
    repos.devices.set_offline_notified(device.id, True)
    r = put(client, dsign)
    assert r.status_code == 200 and r.json["status"] != "unregistered"
    d = repos.devices.get(device.id)
    assert d.status == "active" and d.fcm_token == NEW and d.offline_notified is False


def test_unregistered_failed_jobs_stay_failed(client, dsign, repos, device, account, services):
    from smsgw.db.repos import Job
    repos.jobs.create(Job(id="j1", account_id=account.id, device_id=device.id, to_enc=b"x",
                          to_blind="b", text_enc=b"y", state="queued", created_ts=1, updated_ts=1))
    repos.jobs.set_state("j1", "failed", 2, expect="queued", failure_reason="device_unregistered")
    repos.devices.update_status(device.id, "unregistered")
    assert put(client, dsign).status_code == 200
    j = repos.jobs.get("j1")
    assert j.state == "failed" and j.failure_reason == "device_unregistered"
    assert repos.jobs.list_queued_for_device(device.id) == []


@pytest.mark.parametrize("st", ["revoked", "blocked", "disabled", "pending"])
def test_other_states_rejected_generic_401(client, dsign, repos, device, st):
    repos.devices.update_status(device.id, st)
    r = put(client, dsign)
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}
    assert repos.devices.get(device.id).fcm_token == "t"


def test_unreachable_allowed_and_kept(client, dsign, repos, device):
    repos.devices.update_status(device.id, "unreachable")
    assert put(client, dsign).status_code == 200
    assert repos.devices.get(device.id).status == "unreachable"   # only a heartbeat restores it


def test_inactive_owner_rejected(client, dsign, repos, device, account):
    repos.devices.update_status(device.id, "unregistered")
    repos.accounts.set_status(account.id, "disabled")
    assert put(client, dsign).status_code == 401


def test_bad_signature_and_stale_timestamp_and_unknown_bearer(client, dsign, clock):
    raw = json.dumps({"fcm_token": NEW}).encode()
    h = dsign(URL, raw, method="PUT")
    h["X-Device-Signature"] = dsign(URL, b"other", method="PUT")["X-Device-Signature"]
    assert client.put(URL, data=raw, headers=h).status_code == 401
    assert put(client, dsign, ts=clock.t - 301).status_code == 401
    assert put(client, dsign, bearer="smsgwd_nope").status_code == 401
    assert client.put(URL, data=raw).status_code == 401


def test_body_signature_binds_token(client, dsign):
    raw = json.dumps({"fcm_token": NEW}).encode()
    h = dsign(URL, b"{}", method="PUT")
    assert client.put(URL, data=raw, headers=h).status_code == 401


@pytest.mark.parametrize("tok", ["short", "a" * 19, "a" * 4097, "has space " + "a" * 30,
                                 "tab\t" + "a" * 30, "nl\n" + "a" * 30, "nul\x00" + "a" * 30,
                                 "", None, 12345, ["x" * 30]])
def test_invalid_token_422(client, dsign, repos, device, tok):
    r = put(client, dsign, token=tok)
    assert r.status_code == 422, tok
    assert repos.devices.get(device.id).fcm_token == "t"


@pytest.mark.parametrize("raw", [b"[]", b"not json", b"{}", b'{"other": 1}'])
def test_bad_body(client, dsign, raw):
    assert put(client, dsign, raw=raw).status_code in (400, 422)


def test_boundary_lengths_ok(client, dsign):
    assert put(client, dsign, token="a" * 20).status_code == 200
    assert put(client, dsign, token="b" * 4096).status_code == 200


def test_rate_limit_per_device(client, dsign, repos, device):
    for i in range(10):
        assert put(client, dsign, token=f"{i}" * 30).status_code == 200
    r = put(client, dsign, token="z" * 30)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert r.json == {"error": "rate_limited"}


def test_other_device_endpoints_still_reject_unregistered(client, dsign, repos, device):
    repos.devices.update_status(device.id, "unregistered")
    hb = json.dumps({"battery": 1}).encode()
    p = "/api/v1/device/heartbeat"
    assert client.post(p, data=hb, headers=dsign(p, hb)).status_code == 401
    p = "/api/v1/device/jobs/pull"
    assert client.post(p, data=b"", headers=dsign(p, b"")).status_code == 401
    assert repos.devices.get(device.id).status == "unregistered"


def test_doorbell_sends_to_the_new_token(repos, device, clock):
    """Doorbell/probe/scheduler re-read the device row, so the stored token is what FCM gets."""
    import dataclasses
    from smsgw.crypto.envelope import EnvelopeCrypto
    from smsgw.doorbell import DoorbellService
    from smsgw.fcm import FcmResult

    sent = []

    class Client:
        def send(self, tok, data):
            sent.append(tok)
            return FcmResult("ok")

    class Prov:
        def get(self):
            return Client()

    class S:
        public_url = "https://x"

    crypto = EnvelopeCrypto(b"k" * 32)
    repos.devices.update_fcm_token(device.id, NEW)
    d = dataclasses.replace(repos.devices.get(device.id),
                            push_key_enc=crypto.encrypt(b"p" * 32, device.id.encode()))
    DoorbellService(repos, crypto, Prov(), S, None, clock).ring(d, "ping", "p1")
    assert sent == [NEW]
