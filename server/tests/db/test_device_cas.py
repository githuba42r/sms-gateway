"""Task 38: the two conditional device updates (repair and doorbell UNREGISTERED) are atomic compare-and-swaps.
Runs on every DB the suite is pointed at (TEST_DATABASE_URL)."""
import threading

import pytest

TERMINAL = ["revoked", "blocked", "disabled", "pending"]


@pytest.mark.parametrize("st", TERMINAL)
def test_repair_refused_in_terminal_states(repos, device, st):
    repos.devices.update_fcm_token(device.id, "old")
    repos.devices.update_status(device.id, st)
    assert repos.devices.update_fcm_token_if_usable(device.id, "n" * 30) is None
    d = repos.devices.get(device.id)
    assert d.status == st and d.fcm_token == "old"


def test_repair_unknown_device_refused(repos):
    assert repos.devices.update_fcm_token_if_usable("nope", "n" * 30) is None


@pytest.mark.parametrize("st", ["active", "unreachable"])
def test_repair_usable_keeps_status_and_offline_flag(repos, device, st):
    repos.devices.update_status(device.id, st)
    repos.devices.set_offline_notified(device.id, True)
    assert repos.devices.update_fcm_token_if_usable(device.id, "n" * 30) is False   # not restored
    d = repos.devices.get(device.id)
    assert d.status == st and d.fcm_token == "n" * 30 and d.offline_notified is True


def test_repair_restores_unregistered(repos, device):
    repos.devices.update_status(device.id, "unregistered")
    repos.devices.set_offline_notified(device.id, True)
    assert repos.devices.update_fcm_token_if_usable(device.id, "n" * 30) is True
    d = repos.devices.get(device.id)
    assert d.status == "active" and d.fcm_token == "n" * 30 and d.offline_notified is False


def test_unregistered_cas_matches_only_the_sent_token(repos, device):
    repos.devices.update_fcm_token(device.id, "sent-token")
    assert repos.devices.mark_unregistered_if_token(device.id, "other-token") is False
    assert repos.devices.get(device.id).status == "active"
    assert repos.devices.mark_unregistered_if_token(device.id, "sent-token") is True
    assert repos.devices.get(device.id).status == "unregistered"
    assert repos.devices.mark_unregistered_if_token(device.id, "sent-token") is False   # already


@pytest.mark.parametrize("st", TERMINAL)
def test_unregistered_cas_never_overwrites_terminal_states(repos, device, st):
    repos.devices.update_fcm_token(device.id, "sent-token")
    repos.devices.update_status(device.id, st)
    assert repos.devices.mark_unregistered_if_token(device.id, "sent-token") is False
    assert repos.devices.get(device.id).status == st


def test_threaded_block_vs_repair_never_resurrects(repos, device):
    """Whatever the interleaving, a device that was blocked stays blocked and the final state is consistent."""
    for i in range(30):
        repos.devices.update_status(device.id, "unregistered")
        repos.devices.update_fcm_token(device.id, "old")
        go = threading.Barrier(2)

        def repair():
            go.wait()
            repos.devices.update_fcm_token_if_usable(device.id, f"new-{i:02d}" + "x" * 20)

        def block():
            go.wait()
            repos.devices.update_status(device.id, "blocked")

        ts = [threading.Thread(target=repair), threading.Thread(target=block)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert repos.devices.get(device.id).status == "blocked"
