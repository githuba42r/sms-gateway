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

    def deliver_due(self, now, budget_s=None):
        return self._do("deliver", 0)

    def prune_deliveries(self, now):
        return self._do("prune", 0)


def mk(repos, rec=None, t=1000.0, holder=None, clock=None):
    rec = rec or Rec()
    clock = clock if clock is not None else [t]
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
        assert "retry:j2" in rec.calls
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
    assert v == "h1|1045.000"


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


# ---- lease held for the whole tick ----
class Slow(Rec):
    """Steps advance the shared clock; a hook runs mid-step."""

    def __init__(self, clock, advance=None, on=None, **kw):
        super().__init__(**kw)
        self.clock, self.advance, self.on = clock, advance or {}, on or {}

    def _do(self, name, ret):
        self.clock[0] += self.advance.get(name, 0)
        if name in self.on:
            self.on[name]()
        return super()._do(name, ret)


def test_second_scheduler_cannot_act_inside_slow_deliver_due(repos):
    clock = [1000.0]
    other_rec = Rec()
    b = Scheduler(other_rec, other_rec, other_rec, repos.settings, lambda: clock[0])
    seen = []
    rec = Slow(clock, advance={"expire": 40, "probes": 40},   # 80 s of work: > one lease TTL
               on={"deliver": lambda: seen.append(b.tick(clock[0]))})
    a = Scheduler(rec, rec, rec, repos.settings, lambda: clock[0])
    assert a.tick() is True
    assert seen == [False] and other_rec.calls == []


def test_renewal_failure_aborts_remaining_steps(repos, caplog):
    clock = [1000.0]
    other_rec = Rec()
    b = Scheduler(other_rec, other_rec, other_rec, repos.settings, lambda: clock[0])
    took = []
    rec = Slow(clock, advance={"expire": 100}, on={"expire": lambda: took.append(b.tick(clock[0]))})
    a = Scheduler(rec, rec, rec, repos.settings, lambda: clock[0])
    with caplog.at_level(logging.WARNING):
        assert a.tick() is False
    assert took == [True]                       # lease lapsed mid-tick and b took it
    assert "probes" not in rec.calls and "deliver" not in rec.calls and "prune" not in rec.calls
    assert caplog.text.count("lease lost") == 1


def test_deliver_budget_stays_inside_lease(repos):
    clock = [1000.0]
    seen = []

    class Hooks(Rec):
        def deliver_due(self, now, budget_s=None):
            seen.append(budget_s)
            return 0

    rec = Slow(clock, advance={"expire": 12})
    a = Scheduler(rec, rec, Hooks(), repos.settings, lambda: clock[0])
    a.tick()
    # renewed at 1012 -> lease to 1057; budget = 45 - safety 10 - one attempt 15 = 20
    assert seen == [20.0] and seen[0] <= 45 - 10


def test_doorbell_budget_respected(repos):
    clock = [1000.0]
    rec = Slow(clock, advance={"retry:j1": 8, "retry:j2": 8})
    a = Scheduler(rec, rec, rec, repos.settings, lambda: clock[0])

    class J:
        def __init__(self, i):
            self.id = f"j{i}"

    rec.due_for_doorbell = lambda now: [J(i) for i in range(1, 50)]
    rec.retry_doorbell = lambda jid, now: (rec.calls.append("r:" + jid),
                                           clock.__setitem__(0, clock[0] + 8))[1]
    a.tick()
    assert len([c for c in rec.calls if c.startswith("r:")]) == 3   # 8,16,24 >= 20 after the third


def test_doorbell_job_cap(repos):
    rec = Rec()
    a = Scheduler(rec, rec, rec, repos.settings, lambda: 1000.0)

    class J:
        def __init__(self, i):
            self.id = i

    rec.due_for_doorbell = lambda now: [J(i) for i in range(250)]
    n = []
    rec.retry_doorbell = lambda jid, now: n.append(jid)
    a.tick()
    assert len(n) == 100


def test_stop_releases_lease(repos):
    a, ra, _ = mk(repos)
    b, rb, _ = mk(repos)
    a.tick(1000)
    a.stop()
    assert b.tick(1001) is True
    b.stop()
