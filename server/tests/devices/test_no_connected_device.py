"""Task 49: the no-connected-device guard. "Connected" = device status `active`. Nothing is queued on a refusal."""
import pytest

from contacts.conftest import World

SEND = "/api/v1/messages"


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def send(w, **kw):
    body = {"to": "0412345678", "text": "hi", **kw}
    return w.client.post(SEND, json=body, headers=w.csrf)


def jobs_of(w):
    return w.ns.repos.jobs.list_for_account(w.acct.id)


def setstatus(w, dev, status):
    w.ns.repos.devices.update_status(dev.device_id, status)


def test_no_device_at_all_is_no_connected_device(w):
    w.ns.repos.devices.delete(w.dev.device_id)
    r = send(w)
    assert r.status_code == 409 and r.json["error"] == "no_connected_device"
    assert "paired" in r.json["detail"]
    assert jobs_of(w) == []


@pytest.mark.parametrize("status", ["unreachable", "unregistered", "blocked", "revoked"])
def test_only_inactive_device_is_no_connected_device(w, status):
    setstatus(w, w.dev, status)
    r = send(w)
    assert r.status_code == 409 and r.json["error"] == "no_connected_device"
    assert "no phone is connected" in r.json["detail"]
    assert jobs_of(w) == []


def test_one_active_device_sends(w):
    r = send(w)
    assert r.status_code == 202 and len(jobs_of(w)) == 1


def test_stale_heartbeat_but_active_is_still_connected(w):
    w.ns.repos.devices.update_heartbeat(w.dev.device_id, 1)
    assert send(w).status_code == 202


def test_default_unreachable_other_active_is_refused_not_rerouted(w):
    other = w.more_device()
    assert w.ns.repos.accounts.get(w.acct.id).default_device_id == w.dev.device_id
    setstatus(w, w.dev, "unreachable")
    r = send(w)
    assert r.status_code == 409 and r.json["error"] == "device_not_connected"
    assert jobs_of(w) == []
    # explicit device_id goes through
    r = send(w, device_id=other.device_id)
    assert r.status_code == 202 and r.json["jobs"] and jobs_of(w)[0].device_id == other.device_id


def test_explicit_device_not_connected(w):
    other = w.more_device()
    setstatus(w, other, "unreachable")
    r = send(w, device_id=other.device_id)
    assert r.status_code == 409 and r.json["error"] == "device_not_connected"
    assert jobs_of(w) == []


def test_explicit_unknown_or_foreign_device_stays_no_device(w):
    _, _, bobdev = w.other_user()
    for did in ("nope", bobdev.device_id):
        r = send(w, device_id=did)
        assert r.status_code == 409 and r.json["error"] == "no_device"
    assert jobs_of(w) == []


def test_no_default_picks_an_active_device(w):
    w.more_device()
    w.ns.repos.accounts.set_default_device(w.acct.id, None)
    setstatus(w, w.dev, "unreachable")
    r = send(w)
    assert r.status_code == 202 and jobs_of(w)[0].device_id != w.dev.device_id


def test_token_bound_device_not_connected(w):
    h = w.token(["send"], device_id=w.dev.device_id)
    setstatus(w, w.dev, "unreachable")
    r = w.client.post(SEND, json={"to": "0412345678", "text": "hi"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "device_not_connected"
    assert jobs_of(w) == []


def test_token_account_wide_no_device(w):
    h = w.token(["send"])
    setstatus(w, w.dev, "unreachable")
    r = w.client.post(SEND, json={"to": "0412345678", "text": "hi"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "no_connected_device"


def test_bulk_refused_queues_nothing(w):
    setstatus(w, w.dev, "unreachable")
    r = send(w, to=["0412345671", "0412345672", "0412345673"])
    assert r.status_code == 409 and jobs_of(w) == []


def test_idempotent_replay_still_returns_prior_jobs_when_disconnected(w):
    h = dict(w.csrf, **{"Idempotency-Key": "k1"})
    r1 = w.client.post(SEND, json={"to": "0412345678", "text": "hi"}, headers=h)
    assert r1.status_code == 202
    setstatus(w, w.dev, "unreachable")
    r2 = w.client.post(SEND, json={"to": "0412345678", "text": "hi"}, headers=h)
    assert r2.status_code == 200 and r2.json["jobs"][0]["id"] == r1.json["jobs"][0]["id"]
    # a NEW key is refused and queues nothing new
    h2 = dict(w.csrf, **{"Idempotency-Key": "k2"})
    r3 = w.client.post(SEND, json={"to": "0412345678", "text": "hi"}, headers=h2)
    assert r3.status_code == 409 and len(jobs_of(w)) == 1


def test_validation_errors_still_win_over_device_errors(w):
    setstatus(w, w.dev, "unreachable")
    assert send(w, to="abc").status_code == 422
