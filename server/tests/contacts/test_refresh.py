"""Periodic contacts refresh (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §8.1): the server rings the
``contacts`` doorbell for phones whose last completed sync is older than CONTACTS_REFRESH_S. Due / not due, disabled, outstanding
ring, jitter bound, batch bound, skipped devices, and no contact data in the logs."""
import logging

import pytest

from smsgw import contactrefresh as cr
from smsgw.contactrefresh import ContactRefresh, jitter_s
from smsgw.crypto.doorbell import open_doorbell

from .conftest import World, c

IV = 21600
NAMES = [c("1", "Zebediah Quillfeather", "0412 345 678"), c("2", "Anna Nguyen", "+61 2 9374 4000")]
MAX_J = min(IV * cr.JITTER_FRACTION, cr.JITTER_MAX_S)


def contacts_rings(w, dev=None):
    """Contacts doorbells sent to ``dev`` (default: alice's phone)."""
    dev = dev or w.dev
    out = []
    for i in range(len(w.fcm.calls)):
        try:
            msg = open_doorbell(dev.push_key, w.fcm.data(i))
        except Exception:  # noqa: BLE001  (another device's doorbell)
            continue
        if msg["type"] == "contacts":
            out.append(msg)
    return out


def synced(w, dev=None, at=None):
    if at is not None:
        w.clock.t = at
    assert w.upload(NAMES, dev=dev).status_code == 200
    return int(w.clock.t)


def run(w, at):
    w.clock.t = at
    return w.ns.contacts_refresh.run(at)


def due_at(w, t0, dev=None):
    return t0 + IV + jitter_s((dev or w.dev).device_id, IV)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_default_interval_and_wiring(w):
    assert w.ns.contacts_refresh.interval_s == IV and w.ns.contacts_refresh.enabled


def test_not_due_then_due(w):
    t0 = synced(w)
    assert run(w, t0 + IV - 1)["due"] == 0
    assert run(w, due_at(w, t0) - 1)["due"] == 0 or jitter_s(w.dev.device_id, IV) < 1
    assert contacts_rings(w) == []
    out = run(w, due_at(w, t0) + 1)
    assert out == {"due": 1, "rang": 1, "failed": 0}
    assert len(contacts_rings(w)) == 1


def test_never_synced_devices_are_never_rung(w):
    w.clock.t += 10 * IV
    assert run(w, w.clock.t)["due"] == 0
    assert w.fcm.calls == [] or contacts_rings(w) == []


def test_disabled_with_zero(tmp_path):
    w = World(tmp_path, settings={"contacts_refresh_s": 0})
    t0 = synced(w)
    assert not w.ns.contacts_refresh.enabled
    assert run(w, t0 + 100 * IV)["due"] == 0
    w.app.extensions["scheduler"].tick(t0 + 100 * IV)
    assert contacts_rings(w) == []


def test_no_ring_while_one_is_outstanding_and_at_most_once_per_interval(w):
    t0 = synced(w)
    t1 = int(due_at(w, t0)) + 1
    assert run(w, t1)["rang"] == 1
    for dt in (15, 60, 3600, IV - 1):                  # the phone has not answered: no second ring within the interval
        assert run(w, t1 + dt)["due"] == 0
    assert len(contacts_rings(w)) == 1
    assert run(w, t1 + IV)["rang"] == 1                # asked again once the interval passed
    assert len(contacts_rings(w)) == 2


def test_a_completed_sync_restarts_the_interval(w):
    t0 = synced(w)
    t1 = int(due_at(w, t0)) + 1
    run(w, t1)
    t2 = synced(w, at=t1 + 120)                        # the phone answered the ring
    assert run(w, t1 + IV + 1)["due"] == 0             # its sync is fresh
    assert run(w, due_at(w, t2) + 1)["rang"] == 1


def test_a_ring_from_the_web_counts_as_outstanding(w):
    t0 = synced(w)
    w.clock.t = t0 + IV - 60
    r = w.client.post(f"/api/v1/devices/{w.dev.device_id}/contacts/sync", headers=w.csrf)
    assert r.status_code == 202
    assert run(w, due_at(w, t0) + 1)["due"] == 0
    assert run(w, t0 + 2 * IV - 59)["due"] == 1


def test_a_failed_ring_is_not_retried_every_tick(w):
    t0 = synced(w)
    w.fcm.status = 500
    t1 = int(due_at(w, t0)) + 1
    out = run(w, t1)
    assert out["due"] == 1 and out["failed"] == 1
    w.fcm.status = 200
    assert run(w, t1 + 15)["due"] == 0


def test_an_upload_under_way_is_not_interrupted(w):
    t0 = synced(w)
    t1 = int(due_at(w, t0)) + 1
    w.clock.t = t1 - 30
    assert w.upload(NAMES, sync_id="sync-00000002", final=False).status_code == 200
    assert run(w, t1)["due"] == 0
    assert run(w, t1 + cr.UPLOAD_STALL_S)["rang"] == 1    # stalled: ask again


@pytest.mark.parametrize("how", ["blocked", "unreachable", "unregistered", "no_fcm", "owner_disabled"])
def test_skipped_devices(w, how):
    t0 = synced(w)
    r = w.ns.repos
    if how == "no_fcm":
        r.devices.update_fcm_token(w.dev.device_id, None)
    elif how == "owner_disabled":
        r.accounts.set_status(w.acct.id, "disabled")
    else:
        r.devices.transition(w.dev.device_id, None, how)
    assert run(w, t0 + 10 * IV)["due"] == 0
    assert contacts_rings(w) == []


def test_forgetting_contacts_stops_the_refresh(w):
    t0 = synced(w)
    r = w.client.delete(f"/api/v1/devices/{w.dev.device_id}/contacts", headers=w.csrf, json={"confirm": "forget"})
    assert r.status_code == 200
    assert run(w, t0 + 10 * IV)["due"] == 0


def test_nothing_without_push(tmp_path):
    w = World(tmp_path, settings={"fcm_service_account": None})
    t0 = synced(w)
    assert run(w, t0 + 10 * IV) == {"due": 0, "rang": 0, "failed": 0}


def test_jitter_is_bounded_and_fixed_per_device():
    ids = [f"{i:032x}" for i in range(2000)]
    js = [jitter_s(d, IV) for d in ids]
    assert all(0 <= j < MAX_J for j in js) and MAX_J == 1800
    assert max(js) > 0.9 * MAX_J and min(js) < 0.1 * MAX_J          # spread over the window
    assert js == [jitter_s(d, IV) for d in ids]
    assert all(0 <= jitter_s(d, 600) < 60 for d in ids[:200])         # a tenth of a short interval


def test_batch_bound_per_run(w, monkeypatch):
    monkeypatch.setattr(cr, "BATCH", 2)
    devs = [w.dev, w.more_device("Tab", "fcm-t"), w.more_device("Old", "fcm-o")]
    t0 = int(w.clock.t)
    for d in devs:
        synced(w, dev=d, at=t0)
    late = t0 + IV + MAX_J + 1
    assert run(w, late)["due"] == 2
    assert run(w, late + 60)["due"] == 1
    assert run(w, late + 120)["due"] == 0
    assert sum(len(contacts_rings(w, d)) for d in devs) == 3


def test_scheduler_runs_it_at_most_once_a_minute(w):
    calls = []
    real = w.ns.contacts_refresh.run
    w.ns.contacts_refresh.run = lambda now: calls.append(now) or real(now)
    s = w.app.extensions["scheduler"]
    t = w.clock.t
    for dt in (0, 15, 30, 45, 61, 75):
        s.tick(t + dt)
    assert len(calls) == 2


def test_no_names_or_numbers_in_logs(w, caplog):
    caplog.set_level(logging.DEBUG)
    t0 = synced(w)
    run(w, due_at(w, t0) + 1)
    w.fcm.status = 500
    run(w, due_at(w, t0) + IV + 2)
    text = caplog.text
    assert "contacts refresh: due=1 rang=1 failed=0" in text
    for secret in ("Zebediah", "Quillfeather", "Anna", "Nguyen", "0412", "345 678", "412345678", "9374", "93744000"):
        assert secret not in text, secret
