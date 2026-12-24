"""Task 49: first-device default claim (inside the create/repair transaction) and the default swap CAS.
Runs on every DB the suite is pointed at (TEST_DATABASE_URL)."""
import threading

from smsgw.db.repos import Device, Sim


def mk(repos, did, acct, **kw):
    return repos.devices.create(Device(id=did, account_id=acct.id, name=did, created_ts=1, **kw),
                                [Sim(device_id=did, subscription_id=1)], claim_default=True)


def default(repos, acct):
    return repos.accounts.get(acct.id).default_device_id


def test_first_claims_second_does_not(repos, account):
    mk(repos, "d1", account)
    mk(repos, "d2", account)
    assert default(repos, account) == "d1"


def test_claim_is_off_by_default(repos, account):
    repos.devices.create(Device(id="x", account_id=account.id, name="x", created_ts=1))
    assert default(repos, account) is None


def test_cleared_default_not_reclaimed_while_others_exist(repos, account):
    mk(repos, "d1", account)
    repos.accounts.set_default_device(account.id, None)
    mk(repos, "d2", account)
    assert default(repos, account) is None


def test_other_accounts_do_not_interfere(repos, account):
    bob = repos.accounts.create("bob", status="active", now=1)
    mk(repos, "d1", account)
    mk(repos, "b1", bob)
    assert default(repos, account) == "d1" and default(repos, bob) == "b1"


def test_repair_claims_when_alone_and_default_null(repos, account):
    mk(repos, "d1", account)
    repos.accounts.set_default_device(account.id, None)
    assert repos.devices.repair("d1", dict(status="active"), [], 5, claim_default_for=account.id)
    assert default(repos, account) == "d1"


def test_repair_does_not_claim_with_siblings(repos, account):
    mk(repos, "d1", account)
    mk(repos, "d2", account)
    repos.accounts.set_default_device(account.id, None)
    assert repos.devices.repair("d2", dict(status="active"), [], 5, claim_default_for=account.id)
    assert default(repos, account) is None


def test_swap_default_is_a_cas(repos, account):
    mk(repos, "d1", account)
    mk(repos, "d2", account)
    assert repos.accounts.swap_default_device(account.id, "d2", "d1") is False
    assert default(repos, account) == "d1"
    assert repos.accounts.swap_default_device(account.id, "d1", "d2") is True
    assert default(repos, account) == "d2"
    assert repos.accounts.swap_default_device(account.id, "d2", None) is True
    assert default(repos, account) is None


def test_concurrent_first_creates_exactly_one_default(repos, account):
    bar, errs = threading.Barrier(6), []

    def go(i):
        bar.wait()
        try:
            mk(repos, f"c{i}", account)
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    d = default(repos, account)
    assert d in {f"c{i}" for i in range(6)}
