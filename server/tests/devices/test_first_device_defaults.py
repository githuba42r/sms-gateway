"""Task 49: the first device on an account becomes the default device with its first SIM as default SIM."""
import threading

import pytest

from contacts.conftest import World

SIMS2 = [{"subscription_id": 7, "number": "+61400000007", "label": "B"},
         {"subscription_id": 3, "number": "+61400000003", "label": "A"}]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def acct(w):
    return w.ns.repos.accounts.get(w.acct.id)


def dev(w, d):
    return w.ns.repos.devices.get(d.device_id)


def test_first_device_is_default_with_first_sim(w):
    assert acct(w).default_device_id == w.dev.device_id
    assert dev(w, w.dev).default_sim == 1
    assert [s.is_default for s in w.ns.repos.devices.list_sims(w.dev.device_id)] == [True]


def test_first_reported_sim_wins(tmp_path):
    w = World(tmp_path)
    d = w.more_device(sims=SIMS2)
    assert acct(w).default_device_id == w.dev.device_id       # second device never takes the default
    assert dev(w, d).default_sim == 7                          # reported order (the app lists by slot)


def test_second_device_does_not_take_default(w):
    w.more_device()
    assert acct(w).default_device_id == w.dev.device_id


def test_first_again_after_all_deleted(w):
    w.ns.repos.devices.delete(w.dev.device_id)
    w.ns.repos.accounts.set_default_device(w.acct.id, None)
    d = w.more_device()
    assert acct(w).default_device_id == d.device_id


def test_cleared_default_is_not_reclaimed_by_second_device(w):
    w.client.put("/api/v1/account/default-device", json={"device_id": None}, headers=w.csrf)
    w.more_device()
    assert acct(w).default_device_id is None


def test_empty_sims_then_heartbeat_sets_default_sim(tmp_path):
    w = World(tmp_path)
    w.ns.repos.devices.delete(w.dev.device_id)
    w.ns.repos.accounts.set_default_device(w.acct.id, None)
    d = w.more_device(name="T3", fcm_token="fcm-3", sims=[])
    assert dev(w, d).default_sim is None and acct(w).default_device_id == d.device_id
    r = d.post("/api/v1/device/heartbeat", {"sims": SIMS2})
    assert r.status_code == 200
    assert dev(w, d).default_sim == 7
    assert [s.subscription_id for s in w.ns.repos.devices.list_sims(d.device_id) if s.is_default] == [7]


def test_heartbeat_without_sims_key_leaves_null(tmp_path):
    w = World(tmp_path)
    w.ns.repos.devices.delete(w.dev.device_id)
    d = w.more_device(sims=[])
    assert d.post("/api/v1/device/heartbeat", {"battery": 5}).status_code == 200
    assert dev(w, d).default_sim is None


def test_default_sim_disappears_reselects_first_and_audits(w):
    r = w.dev.post("/api/v1/device/heartbeat", {"sims": SIMS2})
    assert r.status_code == 200
    d = dev(w, w.dev)
    assert d.default_sim == 7
    entries = w.ns.services.audit.list(limit=50)
    assert any(e["action"] == "device.default_sim_changed" and e["target_id"] == w.dev.device_id for e in entries)


def test_default_sim_kept_when_still_present(w):
    w.dev.post("/api/v1/device/heartbeat", {"sims": SIMS2})
    w.ns.repos.devices.set_default_sim(w.dev.device_id, 3)
    w.dev.post("/api/v1/device/heartbeat", {"sims": SIMS2[::-1]})
    assert dev(w, w.dev).default_sim == 3


def test_default_sim_disappears_and_no_sims_left_is_null(w):
    w.dev.post("/api/v1/device/heartbeat", {"sims": []})
    assert dev(w, w.dev).default_sim is None


def test_removing_default_promotes_oldest_active(w):
    w.clock.t += 10
    b = w.more_device(name="B", fcm_token="fcm-b")
    w.clock.t += 10
    c = w.more_device(name="C", fcm_token="fcm-c")
    w.ns.repos.devices.update_status(b.device_id, "unreachable")
    r = w.client.delete(f"/api/v1/devices/{w.dev.device_id}", json={"confirm": "remove"}, headers=w.csrf)
    assert r.status_code == 200
    assert acct(w).default_device_id == c.device_id          # oldest ACTIVE, B is unreachable
    assert dev(w, c).default_sim == 1


def test_removing_default_with_no_active_promotes_oldest(w):
    w.clock.t += 10
    b = w.more_device(name="B", fcm_token="fcm-b")
    w.clock.t += 10
    c = w.more_device(name="C", fcm_token="fcm-c")
    for d in (b, c):
        w.ns.repos.devices.update_status(d.device_id, "unreachable")
    w.client.delete(f"/api/v1/devices/{w.dev.device_id}", json={"confirm": "remove"}, headers=w.csrf)
    assert acct(w).default_device_id == b.device_id


def test_removing_default_sets_unset_default_sim_of_successor(tmp_path):
    w = World(tmp_path)
    b = w.more_device(name="B", fcm_token="fcm-b", sims=[])
    w.dev  # noqa
    w.ns.repos.devices.replace_sims(b.device_id, [__import__("smsgw.db.repos", fromlist=["Sim"]).Sim(b.device_id, 9)])
    assert dev(w, b).default_sim is None
    w.client.delete(f"/api/v1/devices/{w.dev.device_id}", json={"confirm": "remove"}, headers=w.csrf)
    assert acct(w).default_device_id == b.device_id and dev(w, b).default_sim == 9


def test_removing_non_default_keeps_default(w):
    b = w.more_device()
    w.client.delete(f"/api/v1/devices/{b.device_id}", json={"confirm": "remove"}, headers=w.csrf)
    assert acct(w).default_device_id == w.dev.device_id


def test_removing_last_device_leaves_no_default(w):
    w.client.delete(f"/api/v1/devices/{w.dev.device_id}", json={"confirm": "remove"}, headers=w.csrf)
    assert acct(w).default_device_id is None


def test_two_concurrent_first_registrations_one_default(w):
    w.ns.repos.devices.delete(w.dev.device_id)
    w.ns.repos.accounts.set_default_device(w.acct.id, None)
    toks = []
    for _ in range(2):
        r = w.client.post("/api/v1/devices/pair", headers=w.csrf)
        import json
        toks.append(json.loads(r.json["payload_json"])["token"])
    from e2e_helpers import DeviceClient
    devs = [DeviceClient(w.app.test_client(), w.clock) for _ in range(2)]
    bar = threading.Barrier(2)
    res = []

    def go(i):
        bar.wait()
        res.append(devs[i].register(toks[i], fcm_token=f"fcm-r{i}", name=f"R{i}").status_code)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert res == [201, 201]
    ids = {d.device_id for d in devs}
    assert acct(w).default_device_id in ids
