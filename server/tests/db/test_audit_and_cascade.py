"""Task 23 repos: audit_log (migration 0006) and the hard-delete cascades behind admin 'delete user / remove device'.
Runs on SQLite by default and on PostgreSQL / MariaDB when TEST_DATABASE_URL is set."""
from smsgw.db.repos import ApiToken, AuditEntry, Device, Job, Sim, Webhook


def test_audit_roundtrip_order_filters_and_limit(repos):
    for i, (act, tt) in enumerate((("user.block", "user"), ("device.block", "device"), ("user.delete", "user"),
                                   ("settings.auth.update", "settings"))):
        repos.audit.add(AuditEntry(id=f"a{i}", ts=100 + i, action=act, actor_id="adm", target_type=tt,
                                   target_id=f"t{i}", detail="fields=x"))
    allr = repos.audit.list()
    assert [e.id for e in allr] == ["a3", "a2", "a1", "a0"]                         # newest first
    assert [e.id for e in repos.audit.list(action="user.block")] == ["a0"]
    assert [e.id for e in repos.audit.list(target_type="user")] == ["a2", "a0"]
    assert [e.id for e in repos.audit.list(actor_id="adm", limit=2)] == ["a3", "a2"]
    assert repos.audit.list(actor_id="nobody") == []


def test_delete_account_cascades_everything_it_owns(repos):
    a = repos.accounts.create("victim", status="active", now=1)
    keep = repos.accounts.create("bystander", status="active", now=1)
    d = repos.devices.create(Device(id="d1", account_id=a.id, name="P", created_ts=1), [Sim(device_id="d1", subscription_id=1)])
    k = repos.devices.create(Device(id="d2", account_id=keep.id, name="K", created_ts=1))
    repos.jobs.create(Job(id="j1", account_id=a.id, device_id=d.id, to_enc=b"t", to_blind="b", text_enc=b"x",
                          created_ts=1, updated_ts=1))
    repos.tokens.create(ApiToken(id="t1", account_id=a.id, token_hash="h1", scopes=["send"], created_ts=1))
    repos.webhooks.create(Webhook(id="w1", account_id=a.id, url="https://h.example/x", secret_enc=b"s", events=["message.sent"]))
    assert repos.accounts.delete(a.id) is True and repos.accounts.delete(a.id) is False
    assert repos.accounts.get(a.id) is None and repos.devices.get("d1") is None
    assert repos.devices.list_sims("d1") == [] and repos.jobs.get("j1") is None
    assert repos.tokens.get("t1") is None and repos.webhooks.get("w1") is None
    assert repos.accounts.get(keep.id) is not None and repos.devices.get(k.id) is not None   # others untouched


def test_device_delete_cascades_jobs_and_sims(repos):
    a = repos.accounts.create("o", status="active", now=1)
    repos.devices.create(Device(id="d1", account_id=a.id, name="P", created_ts=1), [Sim(device_id="d1", subscription_id=1)])
    repos.jobs.create(Job(id="j1", account_id=a.id, device_id="d1", to_enc=b"t", to_blind="b", text_enc=b"x",
                          created_ts=1, updated_ts=1))
    repos.devices.delete("d1")
    assert repos.jobs.get("j1") is None and repos.devices.list_sims("d1") == []
    assert repos.accounts.get(a.id) is not None
    assert repos.jobs.count_queued() == 0
    assert [x.id for x in repos.devices.list_all()] == []
