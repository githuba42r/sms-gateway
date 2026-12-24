"""AccountRepo.guarded_change: the last-active-administrator invariant under real concurrency.
SQLite by default; PostgreSQL / MariaDB when TEST_DATABASE_URL is set (the write-skew case a plain conditional
UPDATE would miss under READ COMMITTED / snapshot isolation)."""
import threading

import pytest

from smsgw.db.repos import AuditEntry


def _race(fns):
    gate = threading.Barrier(len(fns))
    out = [None] * len(fns)

    def run(i):
        gate.wait()
        out[i] = fns[i]()
    ts = [threading.Thread(target=run, args=(i,)) for i in range(len(fns))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


@pytest.mark.parametrize("action", ["delete", "set_status", "set_role"])
def test_mutual_removal_leaves_exactly_one_active_admin(repos, action):
    kw = {"delete": {}, "set_status": {"new_status": "disabled"}, "set_role": {"new_role": "user"}}[action]
    for rnd in range(25):
        a = repos.accounts.create(f"a{rnd}", role="admin", status="active", now=1)
        b = repos.accounts.create(f"b{rnd}", role="admin", status="active", now=1)
        res = _race([lambda: repos.accounts.guarded_change(a.id, action=action, **kw),
                     lambda: repos.accounts.guarded_change(b.id, action=action, **kw)])
        assert sorted(res) == ["last_admin", "ok"], (rnd, res)
        left = [x for x in repos.accounts.list_all() if x.role == "admin" and x.status == "active"]
        assert len(left) == 1
        repos.accounts.delete(left[0].id)
        for x in (a, b):
            repos.accounts.delete(x.id)


def test_audit_entry_is_written_in_the_same_transaction_and_only_on_success(repos):
    a = repos.accounts.create("only", role="admin", status="active", now=1)
    u = repos.accounts.create("plain", status="active", now=1)
    e1 = AuditEntry(id="e1", ts=5, action="user.delete", actor_id="x", target_type="user", target_id=a.id)
    assert repos.accounts.guarded_change(a.id, action="delete", audit=e1) == "last_admin"
    assert repos.audit.list(action="user.delete") == []
    e2 = AuditEntry(id="e2", ts=6, action="user.block", actor_id="x", target_type="user", target_id=u.id)
    assert repos.accounts.guarded_change(u.id, action="set_status", new_status="disabled", audit=e2) == "ok"
    assert [e.id for e in repos.audit.list(action="user.block")] == ["e2"]
    assert repos.accounts.get(u.id).status == "disabled"
