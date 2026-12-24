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
    want = {"error": "device_revoked"} if st == "revoked" else {"error": "device authentication failed"}
    assert r.status_code == 401 and r.json == want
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
                                 "", None, 12345, ["x" * 30],
                                 "zero\u200bwidth" + "a" * 30, "bidi\u202e" + "a" * 30, "caf\u00e9" + "a" * 30,
                                 "\u0661" * 30, "emoji\U0001f600" + "a" * 30, "nbsp\u00a0" + "a" * 30,
                                 "slash/" + "a" * 30, "dot." + "a" * 30])
def test_invalid_token_422(client, dsign, repos, device, tok):
    r = put(client, dsign, token=tok)
    assert r.status_code == 422, tok
    assert repos.devices.get(device.id).fcm_token == "t"


@pytest.mark.parametrize("raw,code", [(b"[]", 400), (b"not json", 400), (b"", 400),
                                      (b"{}", 422), (b'{"other": 1}', 422), (b'{"fcm_token": null}', 422)])
def test_bad_body(client, dsign, raw, code):
    assert put(client, dsign, raw=raw).status_code == code


def test_real_fcm_token_alphabet_accepted(client, dsign, repos, device):
    tok = "dQw4w9WgXcQ:APA91b-_" + "Zz09" * 20
    assert put(client, dsign, token=tok).status_code == 200
    assert repos.devices.get(device.id).fcm_token == tok


def test_boundary_lengths_ok(client, dsign):
    assert put(client, dsign, token="a" * 20).status_code == 200
    assert put(client, dsign, token="b" * 4096).status_code == 200


def test_rate_limit_per_device(client, dsign, repos, device):
    for i in range(10):
        assert put(client, dsign, token=f"{i}" * 30).status_code == 200
    r = put(client, dsign, token="z" * 30)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert r.json == {"error": "rate_limited"}


_HB = json.dumps({"battery": 1}).encode()
_MSG = json.dumps({"messages": [{"device_msg_id": "m1", "direction": "in", "address": "+61400000001",
                                 "body": "hi", "sim_subscription_id": 1, "ts_ms": 1}]}).encode()
_REPORT = json.dumps({"state": "sent"}).encode()
ROUTES = [("POST", "/api/v1/device/heartbeat", _HB), ("POST", "/api/v1/device/jobs/pull", b""),
          ("POST", "/api/v1/device/jobs/j1/report", _REPORT), ("POST", "/api/v1/device/messages", _MSG),
          ("GET", "/api/v1/device/sync-cursor", b""), ("GET", "/api/v1/device/account", b"")]


@pytest.mark.parametrize("method,path,body", ROUTES, ids=[r[1] for r in ROUTES])
def test_other_device_endpoints_still_reject_unregistered(client, dsign, repos, device, method, path, body):
    repos.devices.update_status(device.id, "unregistered")
    r = client.open(path, method=method, data=body, headers=dsign(path, body, method=method))
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}
    d = repos.devices.get(device.id)
    assert d.status == "unregistered" and d.fcm_token == "t"


def test_every_device_route_is_in_the_unregistered_matrix(app):
    routes = {(m, r.rule.replace("<job_id>", "j1")) for r in app.url_map.iter_rules()
              for m in r.methods if r.rule.startswith("/api/v1/device/") and m not in ("HEAD", "OPTIONS")}
    public = {("GET", "/api/v1/device/bootstrap"), ("POST", "/api/v1/device/register")}
    assert routes - public == {(m, p) for m, p, _ in ROUTES} | {("PUT", "/api/v1/device/fcm-token")}


def test_offline_flag_resets_only_when_restoring(client, dsign, repos, device):
    repos.devices.set_offline_notified(device.id, True)       # active device, flag set
    assert put(client, dsign).status_code == 200
    assert repos.devices.get(device.id).offline_notified is True


def _block_after_auth(services, repos, device, status):
    """Simulates the owner unpairing/blocking while the repair PUT is in flight: auth has passed, the write has not."""
    real = services.device_auth.check

    def authenticate(*a, **kw):
        res = real(*a, **kw)
        repos.devices.update_status(device.id, status)
        if status == "revoked":
            repos.devices.update_fcm_token(device.id, None)
        return res
    services.device_auth.check = authenticate


@pytest.mark.parametrize("start", ["unregistered", "active"])
@pytest.mark.parametrize("status", ["revoked", "blocked"])
def test_repair_cannot_resurrect_a_device_blocked_mid_flight(client, dsign, repos, device, services, start, status):
    repos.devices.update_status(device.id, start)
    _block_after_auth(services, repos, device, status)
    r = put(client, dsign)
    assert r.status_code == 401 and r.json == {"error": "device authentication failed"}
    d = repos.devices.get(device.id)
    assert d.status == status and d.fcm_token != NEW
    assert audits(services) == []


def test_blocked_unregistered_device_stays_blocked_after_a_repair_attempt(client, dsign, repos, device, devsvc):
    repos.devices.update_status(device.id, "unregistered")
    assert devsvc.block(repos.devices.get(device.id)) is True
    assert put(client, dsign).status_code == 401
    assert repos.devices.get(device.id).status == "blocked"


def test_admin_can_block_an_unregistered_device(repos, device, devsvc):
    repos.devices.update_status(device.id, "unregistered")
    assert devsvc.block(repos.devices.get(device.id)) is True
    assert repos.devices.get(device.id).status == "blocked"


def test_doorbell_sends_to_the_new_token(repos, services, settings, events, server_key, clock, account, device):
    """The scheduler path (JobService.retry_doorbell) re-reads the row, so a repaired token is what FCM gets."""
    from smsgw.doorbell import DoorbellService
    from smsgw.fcm import FcmResult
    from smsgw.jobs import JobService

    sent = []

    class Client:
        def send(self, tok, data):
            sent.append(tok)
            return FcmResult("retry")

    class Prov:
        def get(self):
            return Client()

    from smsgw.db.repos import Device
    crypto = services.crypto
    repos.devices.create(Device(id="dev2", account_id=account.id, name="P2", fcm_token="t", status="active",
                                push_key_enc=crypto.encrypt(b"p" * 32, b"dev2"), created_ts=1000))
    bell = DoorbellService(repos, crypto, Prov(), settings, events, clock)
    jobs = JobService(repos, crypto, settings, bell, events, server_key, clock)
    [j] = jobs.enqueue(account, "0412345678", "hi", device_id="dev2")     # first ring: the old token
    repos.devices.update_status("dev2", "unregistered")
    assert repos.devices.update_fcm_token_if_usable("dev2", NEW) is True   # repair lands
    jobs.retry_doorbell(j.id, int(clock.t) + 10_000)                       # scheduler path re-reads the row
    assert sent == ["t", NEW]
