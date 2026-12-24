import logging
import threading

import pytest

from smsgw.scheduler import LEASE_KEY, Scheduler


class Rec:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def _do(self, name, ret):
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError("boom secret-detail")
        return ret

    def due_for_doorbell(self, now):
        return self._do("due", [type("J", (), {"id": "j1"})(), type("J", (), {"id": "j2"})()])

    def retry_doorbell(self, job_id, now):
        return self._do("retry:" + job_id, None)

    def expire_sweep(self, now):
        return self._do("expire", None)

    def sweep_probes(self, now):
        return self._do("probes", 0)

    def sweep_offline(self, now):
        return self._do("offline", 0)

    def deliver_due(self, now):
        return self._do("deliver", 0)

    def prune_deliveries(self, now):
        return self._do("prune", 0)


def mk(repos, rec=None, t=1000.0, holder=None):
    rec = rec or Rec()
    clock = [t]
    s = Scheduler(rec, rec, rec, repos.settings, lambda: clock[0], holder=holder)
    return s, rec, clock


def test_tick_runs_all_steps(repos):
    s, rec, _ = mk(repos)
    assert s.tick(1000) is True
    assert rec.calls == ["due", "retry:j1", "retry:j2", "expire", "probes", "offline", "deliver", "prune"]


def test_prune_at_most_hourly(repos):
    s, rec, _ = mk(repos)
    s.tick(1000)
    rec.calls.clear()
    s.tick(1015)
    assert "prune" not in rec.calls
    s.tick(1000 + 3601)
    assert "prune" in rec.calls


@pytest.mark.parametrize("bad", ["due", "retry:j1", "expire", "probes", "offline", "deliver", "prune"])
def test_step_isolation(repos, bad, caplog):
    s, rec, _ = mk(repos, Rec(fail={bad}))
    with caplog.at_level(logging.ERROR):
        assert s.tick(1000) is True
    assert "deliver" in rec.calls and "expire" in rec.calls and "prune" in rec.calls
    if bad != "due":
        assert "retry:j2" in rec.calls or bad == "retry:j1" and "retry:j2" in rec.calls
    text = caplog.text
    assert "RuntimeError" in text and "secret-detail" not in text


def test_two_schedulers_one_acts(repos):
    a, ra, _ = mk(repos)
    b, rb, _ = mk(repos)
    assert a.tick(1000) is True
    assert b.tick(1001) is False
    assert rb.calls == []
    assert a.tick(1015) is True            # holder renews
    assert b.tick(1016) is False
    # lease (45 s) lapses without renewal -> the other takes over
    assert b.tick(1015 + 46) is True
    assert a.tick(1015 + 47) is False


def test_lease_row_format_and_ttl(repos):
    s, _, _ = mk(repos, holder="h1")
    s.tick(1000)
    v = repos.settings.get(LEASE_KEY)
    assert v == "h1|1045"


def test_cas_is_atomic_under_contention(repos):
    wins = []
    ss = [mk(repos)[0] for _ in range(6)]
    barrier = threading.Barrier(6)
    def run(s):
        barrier.wait()
        wins.append(s.tick(1000))
    ts = [threading.Thread(target=run, args=(s,)) for s in ss]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sum(wins) == 1


def test_compare_and_set_repo(repos):
    st = repos.settings
    assert st.compare_and_set("k", None, "a") is True
    assert st.compare_and_set("k", None, "b") is False
    assert st.compare_and_set("k", "x", "b") is False
    assert st.compare_and_set("k", "a", "b") is True and st.get("k") == "b"
