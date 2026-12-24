"""Task 23 fix round 1: the last-active-administrator invariant holds under concurrency, an admin cannot disable
themselves through the legacy approve/reject routes, denied attempts and the user.delete detail are audited, and the
CLI can re-enable a blocked admin."""
import threading

import pytest

from smsgw.identity import hash_password

PW = "correct horse battery"


def _admin(env, name):
    return env.ns.repos.accounts.create(name, role="admin", status="active", now=1, password_hash=hash_password(PW, 1000))


def _login(env, name):
    c = env.app.test_client()
    r = c.post("/api/v1/auth/login", json={"username": name, "password": PW})
    assert r.status_code == 200, r.json
    return c, {"X-CSRF-Token": r.json["csrf_token"]}


def _active_admins(env):
    return [a for a in env.ns.repos.accounts.list_all() if a.role == "admin" and a.status == "active"]


def _race(fns):
    start = threading.Barrier(len(fns))
    out = [None] * len(fns)

    def run(i):
        start.wait()
        out[i] = fns[i]()
    ts = [threading.Thread(target=run, args=(i,)) for i in range(len(fns))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


def _act(env, mode, actor, target):
    from smsgw.adminops import AdminError
    ops = env.ns.adminops

    def f():
        try:
            if mode == "delete":
                ops.delete_user(actor, target.id, target.username)
            elif mode == "block":
                ops.block_user(actor, target.id)
            elif mode == "reject":
                ops.reject_user(actor, target.id)
            else:
                ops.set_role(actor, target.id, "user")
            return "ok"
        except AdminError as e:
            return e.code
    return f


@pytest.mark.parametrize("mode", ["delete", "block", "reject", "role"])
def test_two_admins_acting_on_each_other_never_leave_zero_active_admins(env, mode):
    # exactly two active admins in play (plus the pre-existing 'boss', blocked so it does not count)
    env.ns.repos.accounts.set_status(env.account("boss").id, "disabled")
    for rnd in range(20):
        x, y = _admin(env, f"x{rnd}"), _admin(env, f"y{rnd}")
        res = _race([_act(env, mode, x, y), _act(env, mode, y, x)])
        assert len(_active_admins(env)) >= 1, (mode, rnd, res)
        assert res.count("ok") == 1 and "last_admin" in res, (mode, rnd, res)
        for a in _active_admins(env):
            env.ns.repos.accounts.set_status(a.id, "disabled")


def test_two_admins_race_over_http_delete(env):
    boss, b = env.account("boss"), _admin(env, "b")
    ca, ha = env.admin, env.acsrf
    cb, hb = _login(env, "b")
    res = _race([lambda: ca.delete(f"/api/v1/admin/users/{b.id}", headers=ha, json={"confirm": "b"}).status_code,
                 lambda: cb.delete(f"/api/v1/admin/users/{boss.id}", headers=hb, json={"confirm": "boss"}).status_code])
    assert len(_active_admins(env)) == 1, res
    assert sorted(res)[0] == 200 and sorted(res)[1] in (401, 409), res


def test_role_change_is_guarded_too(env):
    ops = env.ns.adminops
    boss = env.account("boss")
    other = _admin(env, "b")
    ops.set_role(other, boss.id, "user")                    # fine: b stays an active admin
    assert env.account("boss").role == "user"
    from smsgw.adminops import AdminError
    with pytest.raises(AdminError) as e:
        ops.set_role(boss, other.id, "user")
    assert e.value.code == "last_admin"
    assert env.account("b").role == "admin"


def test_block_delete_reject_disable_last_admin_guard_in_the_write(env):
    """Even when the pre-check passed (stale read), the conditional write refuses."""
    b = _admin(env, "b")
    boss = env.account("boss")
    r = env.ns.repos.accounts
    assert r.guarded_change(b.id, action="set_status", new_status="disabled") == "ok"
    assert r.guarded_change(boss.id, action="set_status", new_status="disabled") == "last_admin"
    assert r.guarded_change(boss.id, action="delete") == "last_admin"
    assert r.guarded_change(boss.id, action="set_role", new_role="user") == "last_admin"
    assert env.account("boss").status == "active"
    assert r.guarded_change("nope", action="delete") == "not_found"
    assert r.guarded_change(boss.id, action="set_status", new_status="active", expected_status="disabled") == "state"


# ---- legacy approve/reject routes (IMPORTANT 3) ----
@pytest.mark.parametrize("verb", ["reject", "approve"])
def test_legacy_routes_cannot_modify_self(env, verb):
    me = env.account("boss")
    r = env.admin.post(f"/api/v1/admin/accounts/{me.id}/{verb}", headers=env.acsrf)
    assert r.status_code == 409 and r.json["error"] == "cannot_modify_self"
    assert env.account("boss").status == "active"


def test_legacy_reject_of_other_admin_goes_through_the_last_admin_guard_and_audit(env):
    b = _admin(env, "b")
    cb, hb = _login(env, "b")
    boss = env.account("boss")
    assert cb.post(f"/api/v1/admin/accounts/{boss.id}/reject", headers=hb).status_code == 200      # b remains
    assert env.account("boss").status == "disabled"
    actions = [e["action"] for e in env.ns.services.audit.list()]
    assert "user.reject" in actions
    # boss is blocked now; b is the last admin: nobody else can act on b, and b cannot reject themselves
    assert cb.post(f"/api/v1/admin/accounts/{b.id}/reject", headers=hb).json["error"] == "cannot_modify_self"


def test_legacy_routes_keep_working_for_ordinary_accounts(env):
    p = env.ns.repos.accounts.create("pend", status="pending", email="p@example.com", now=1)
    assert env.admin.post(f"/api/v1/admin/accounts/{p.id}/approve", headers=env.acsrf).status_code == 200
    assert env.account("pend").status == "active"
    assert env.admin.post(f"/api/v1/admin/accounts/{p.id}/reject", headers=env.acsrf).status_code == 200
    assert env.account("pend").status == "disabled"
    assert env.admin.post("/api/v1/admin/accounts/nope/approve", headers=env.acsrf).status_code == 404


# ---- audit (c) ----
def test_denied_attempts_are_audited_without_secrets(env):
    me = env.account("boss")
    env.admin.post(f"/api/v1/admin/users/{me.id}/block", headers=env.acsrf)
    env.admin.delete(f"/api/v1/admin/users/{me.id}", headers=env.acsrf, json={"confirm": "boss"})
    c, _ = env.user("alice")
    al = env.account("alice")
    env.admin.delete(f"/api/v1/admin/users/{al.id}", headers=env.acsrf, json={"confirm": "wrong-secret-typed"})
    ents = env.ns.services.audit.list()
    by = {e["action"]: e for e in ents}
    assert by["user.block.denied"]["detail"] == "reason=cannot_modify_self"
    assert "user.delete.denied" in by
    reasons = {e["detail"] for e in ents if e["action"] == "user.delete.denied"}
    assert reasons == {"reason=cannot_modify_self", "reason=confirmation_required"}
    assert all("wrong-secret-typed" not in (e["detail"] or "") for e in ents)
    assert env.account("alice") is not None


def test_user_delete_audit_carries_the_username_in_the_same_write(env):
    env.user("alice")
    al = env.account("alice")
    assert env.admin.delete(f"/api/v1/admin/users/{al.id}", headers=env.acsrf, json={"confirm": "alice"}).status_code == 200
    e = [x for x in env.ns.services.audit.list() if x["action"] == "user.delete"][0]
    assert e["detail"] == "username=alice" and e["target_id"] == al.id


# ---- CLI recovery ----
def _cli(env, tmp_path, *argv):
    import io
    from smsgw import cli
    out, err = io.StringIO(), io.StringIO()
    st = env.ns.services.settings
    e = {"PUBLIC_URL": st.public_url, "MASTER_KEY_FILE": str(st.master_key_file),
         "SERVER_KEY_FILE": str(st.server_key_file), "DATABASE_URL": st.database_url}
    rc = cli.run(["admin", *argv], e, stdout=out, stderr=err)
    return rc, out.getvalue(), err.getvalue()


def test_cli_enable_reactivates_a_blocked_admin_and_audits(env, tmp_path):
    b = _admin(env, "b")
    cb, hb = _login(env, "b")
    boss = env.account("boss")
    assert cb.post(f"/api/v1/admin/users/{boss.id}/block", headers=hb).status_code == 200
    env.ns.repos.accounts.set_status(b.id, "disabled")           # e.g. both got blocked in turn
    rc, out, err = _cli(env, tmp_path, "enable", "boss")
    assert rc == 0, err
    assert env.account("boss").status == "active"
    assert any(e["action"] == "user.enable" and e["detail"] == "via=cli" for e in env.ns.services.audit.list())


def test_cli_enable_refuses_unknown_and_non_admin_accounts(env, tmp_path):
    env.user("alice")
    assert _cli(env, tmp_path, "enable", "nobody")[0] != 0
    rc, out, err = _cli(env, tmp_path, "enable", "alice")
    assert rc != 0 and "not an administrator" in err


# ---- (d) delete removes queued mail; blocked device's leased job ends unknown, never requeued ----
def test_deleting_a_user_discards_their_pending_outbox_rows(env):
    from smsgw.mail import OUTBOX_AAD
    import json as _json
    env.user("alice", email="alice@example.com")
    env.user("bob", email="bob@example.com")
    ns = env.ns
    crypto = ns.services.crypto

    def queue(to):
        ns.repos.outbox.add(crypto.encrypt(_json.dumps({"to": to, "subject": "s", "text": "t", "html": None}).encode(),
                                           OUTBOX_AAD), 1)
    queue("Alice@Example.com")
    queue("alice@example.com")
    queue("bob@example.com")
    al = env.account("alice")
    assert env.admin.delete(f"/api/v1/admin/users/{al.id}", headers=env.acsrf, json={"confirm": "alice"}).status_code == 200
    left = ns.repos.outbox.list_pending()
    assert len(left) == 1
    assert _json.loads(crypto.decrypt(left[0].payload_enc, OUTBOX_AAD))["to"] == "bob@example.com"


def test_blocked_devices_leased_job_ends_unknown_and_is_never_requeued(env):
    c, csrf, dev = env.user_with_device("alice")
    jid = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "x"}).json["jobs"][0]["id"]
    assert dev.post("/api/v1/device/jobs/pull").status_code == 200            # leased
    assert env.admin.post(f"/api/v1/admin/devices/{dev.device_id}/block", headers=env.acsrf).status_code == 200
    jobs = env.ns.repos.jobs
    assert jobs.get(jid).state == "leased"                                   # block does not touch a leased job
    assert dev.post(f"/api/v1/device/jobs/{jid}/report", {"state": "sent"}).status_code == 401
    env.clock.t += 500                                                        # lease (120 s) lapsed
    sched = env.app.extensions["scheduler"]
    sched.tick(env.clock.t)
    assert jobs.get(jid).state == "unknown" and jobs.get(jid).failure_reason == "lease_expired"
    # unblocking later never brings it back
    assert env.admin.post(f"/api/v1/admin/devices/{dev.device_id}/unblock", headers=env.acsrf).status_code == 200
    env.clock.t += 7200
    sched.tick(env.clock.t)
    assert jobs.get(jid).state == "unknown"
    assert dev.post("/api/v1/device/jobs/pull").status_code == 204
