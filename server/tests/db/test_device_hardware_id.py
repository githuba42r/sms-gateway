"""Task 45: devices.hardware_id uniqueness per account and the atomic repair write.
Runs on every DB the suite is pointed at (TEST_DATABASE_URL)."""
import threading

import pytest

from smsgw.db.repos import Conflict, Device, Job, Sim

HW = "a" * 64


def mk(repos, did, acct, hw=HW, **kw):
    return repos.devices.create(Device(id=did, account_id=acct.id, name=did, created_ts=1, hardware_id=hw, **kw),
                                [Sim(device_id=did, subscription_id=1)])


def test_unique_per_account_conflict(repos, account):
    mk(repos, "d1", account)
    with pytest.raises(Conflict):
        mk(repos, "d2", account)
    assert repos.devices.get("d2") is None and repos.devices.list_sims("d2") == []
    assert repos.devices.by_hardware_id(account.id, HW).id == "d1"


def test_null_hardware_ids_may_repeat_and_other_accounts_may_share(repos, account):
    other = repos.accounts.create("bob", status="active", now=1)
    mk(repos, "n1", account, hw=None)
    mk(repos, "n2", account, hw=None)
    mk(repos, "d1", account)
    mk(repos, "d3", other)
    assert repos.devices.by_hardware_id(other.id, HW).id == "d3"
    assert repos.devices.by_hardware_id(account.id, "b" * 64) is None


def test_repair_is_atomic_and_fails_jobs(repos, account):
    mk(repos, "d1", account, status="unreachable", battery=5)
    for jid, st in (("q", "queued"), ("l", "leased"), ("s", "sent")):
        repos.jobs.create(Job(id=jid, account_id=account.id, device_id="d1", to_enc=b"t", to_blind="b",
                              text_enc=b"x", state=st, created_ts=1, updated_ts=1))
    assert repos.devices.repair("d1", dict(status="active", battery=None, fcm_token="n"),
                                [Sim(device_id="d1", subscription_id=9)], 77) is True
    d = repos.devices.get("d1")
    assert d.status == "active" and d.battery is None and d.fcm_token == "n" and d.hardware_id == HW
    assert [x.subscription_id for x in repos.devices.list_sims("d1")] == [9]
    assert (repos.jobs.get("q").state, repos.jobs.get("q").failure_reason) == ("failed", "device_repaired")
    assert repos.jobs.get("l").state == "unknown" and repos.jobs.get("s").state == "sent"


def test_repair_refused_for_blocked_or_missing(repos, account):
    mk(repos, "d1", account, status="blocked")
    assert repos.devices.repair("d1", dict(status="active"), [], 1) is False
    assert repos.devices.get("d1").status == "blocked" and len(repos.devices.list_sims("d1")) == 1
    assert repos.devices.repair("nope", dict(status="active"), [], 1) is False


def test_concurrent_creates_one_winner(repos, account):
    bar, res = threading.Barrier(6), []

    def go(i):
        bar.wait()
        try:
            mk(repos, f"c{i}", account)
            res.append("ok")
        except Conflict:
            res.append("conflict")
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(res) == ["conflict"] * 5 + ["ok"]
    assert len(repos.devices.list_for_account(account.id)) == 1
