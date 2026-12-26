import pytest
from sqlalchemy.exc import IntegrityError
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from e2e_helpers import google_link
from smsgw.db.repos import (
    ApiToken, Conflict, Device, Job, PairingToken, Sim, Webhook, WebhookDelivery,
)
from smsgw.db.schema import metadata


def mkjob(account, device, jid="j1", created=100, **kw):
    return Job(id=jid, account_id=account.id, device_id=device.id, to_enc=b"to",
               to_blind="bb", text_enc=b"txt", created_ts=created, updated_ts=created, **kw)


def test_migration_matches_schema(engine):
    with engine.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c), metadata)
    assert diff == []


# accounts
def test_create_and_get_account(repos):
    a = repos.accounts.create("bob", google_link=google_link("uid1"), password_hash="h", now=5)
    got = repos.accounts.get(a.id)
    assert got == a
    assert (got.username, got.role, got.status, got.google_link_count, got.created_ts) == ("bob", "user", "pending", 1, 5)
    assert repos.accounts.by_username("bob") == a
    assert repos.accounts.by_google_uid("uid1") == a
    assert repos.accounts.get("nope") is None and repos.accounts.by_username("x") is None


def test_duplicate_username_conflicts(repos):
    repos.accounts.create("bob")
    with pytest.raises(Conflict):
        repos.accounts.create("bob")


def test_pending_and_status(repos):
    a = repos.accounts.create("a")
    b = repos.accounts.create("b", status="active")
    assert [x.id for x in repos.accounts.list_pending()] == [a.id]
    repos.accounts.set_status(a.id, "active")
    assert repos.accounts.list_pending() == []
    assert {x.id for x in repos.accounts.list_all()} == {a.id, b.id}
    assert repos.accounts.count() == 2


def test_account_misc(repos, account, device):
    repos.accounts.set_role(account.id, "admin")
    repos.accounts.set_password_hash(account.id, "newh")
    repos.accounts.set_default_device(account.id, device.id)
    assert repos.accounts.record_failed_login(account.id) == 1
    assert repos.accounts.record_failed_login(account.id) == 2
    repos.accounts.set_locked_until(account.id, 999)
    a = repos.accounts.get(account.id)
    assert (a.role, a.password_hash, a.default_device_id, a.failed_logins, a.locked_until) == ("admin", "newh", device.id, 2, 999)
    repos.accounts.reset_failed_logins(account.id)
    repos.accounts.set_locked_until(account.id, None)
    a = repos.accounts.get(account.id)
    assert (a.failed_logins, a.locked_until) == (0, None)


# devices
def test_device_crud_and_sims(repos, account):
    d = repos.devices.create(
        Device(id="d1", account_id=account.id, name="P", device_auth_hash="ah", push_key_enc=b"\x00\x01", created_ts=1),
        [Sim("d1", 1, b"n1", "Work", True), Sim("d1", 2, b"n2", "Home", False)])
    got = repos.devices.get("d1")
    assert got == d and got.push_key_enc == b"\x00\x01"
    assert repos.devices.by_auth_hash("ah").id == "d1"
    assert [d.id for d in repos.devices.list_for_account(account.id)] == ["d1"]
    assert [s.subscription_id for s in repos.devices.list_sims("d1")] == [1, 2]
    repos.devices.set_default_sim("d1", 2)
    assert repos.devices.get("d1").default_sim == 2
    assert {s.subscription_id: s.is_default for s in repos.devices.list_sims("d1")} == {1: False, 2: True}
    repos.devices.replace_sims("d1", [Sim("d1", 3, None, "x", False)])
    assert [s.subscription_id for s in repos.devices.list_sims("d1")] == [3]


def test_device_updates(repos, device):
    repos.devices.update_status(device.id, "disabled")
    repos.devices.update_fcm_token(device.id, "tok")
    repos.devices.update_heartbeat(device.id, 50, interval_s=60, battery=80, network="wifi",
                                   app_version="1.0", unrestricted_battery=True)
    d = repos.devices.get(device.id)
    assert (d.status, d.fcm_token, d.last_heartbeat_ts, d.heartbeat_interval_s, d.battery,
            d.network, d.app_version, d.unrestricted_battery) == ("disabled", "tok", 50, 60, 80, "wifi", "1.0", True)
    assert [x.id for x in repos.devices.list_by_status("disabled")] == [device.id]
    repos.devices.update_heartbeat(device.id, 70)
    assert repos.devices.get(device.id).battery == 80  # untouched when omitted


def test_device_delete_cascades(repos, account, device):
    repos.devices.replace_sims(device.id, [Sim(device.id, 1)])
    repos.jobs.create(mkjob(account, device))
    repos.devices.delete(device.id)
    assert repos.devices.get(device.id) is None
    assert repos.jobs.get("j1") is None
    assert repos.devices.list_sims(device.id) == []


# jobs
def test_job_create_get_idempotency(repos, account, device):
    j = repos.jobs.create(mkjob(account, device, idempotency_key="k"))
    assert repos.jobs.get("j1") == j
    assert repos.jobs.by_idempotency_key(account.id, "k").id == "j1"
    with pytest.raises(Conflict):
        repos.jobs.create(mkjob(account, device, jid="j2", idempotency_key="k"))
    repos.jobs.create(mkjob(account, device, jid="j3"))
    repos.jobs.create(mkjob(account, device, jid="j4"))  # NULL keys never conflict


def test_lease_next_returns_each_job_once(repos, account, device):
    repos.jobs.create(mkjob(account, device))
    j = repos.jobs.lease_next(device.id, now=200, lease_s=120)
    assert j.id == "j1" and j.state == "leased" and j.lease_expires_ts == 320
    assert repos.jobs.lease_next(device.id, now=201, lease_s=120) is None


def test_lease_next_fifo_and_scoped_to_device(repos, account, device):
    other = repos.devices.create(Device(id="d2", account_id=account.id, name="o", created_ts=1))
    repos.jobs.create(mkjob(account, device, "late", created=20))
    repos.jobs.create(mkjob(account, device, "early", created=10))
    repos.jobs.create(mkjob(account, other, "elsewhere", created=5))
    assert repos.jobs.lease_next(device.id, 100, 10).id == "early"
    assert repos.jobs.lease_next(device.id, 100, 10).id == "late"
    assert repos.jobs.lease_next(other.id, 100, 10).id == "elsewhere"


def test_lease_next_concurrent_no_double_lease(db_url, repos, account, device):
    import threading
    from smsgw.db.engine import make_engine
    from smsgw.db.sql_repos import build_repos
    for i in range(6):
        repos.jobs.create(mkjob(account, device, f"c{i}", created=i))
    eng = make_engine(db_url)
    r2 = build_repos(eng)
    got, lock = [], threading.Lock()

    def work(r):
        while True:
            j = r.jobs.lease_next(device.id, 100, 60)
            if j is None:
                return
            with lock:
                got.append(j.id)

    ts = [threading.Thread(target=work, args=(r,)) for r in (repos, r2, repos, r2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    eng.dispose()
    assert sorted(got) == [f"c{i}" for i in range(6)]


def test_set_state_and_expect(repos, account, device):
    repos.jobs.create(mkjob(account, device))
    assert repos.jobs.set_state("j1", "failed", 300, expect="leased") is False
    assert repos.jobs.get("j1").state == "queued"
    assert repos.jobs.set_state("j1", "failed", 300, failure_reason="boom") is True
    j = repos.jobs.get("j1")
    assert (j.state, j.failure_reason, j.updated_ts) == ("failed", "boom", 300)


def test_update_segments_and_doorbell(repos, account, device):
    repos.jobs.create(mkjob(account, device))
    repos.jobs.update_segments("j1", 5, total=3, sent=2)
    repos.jobs.update_segments("j1", 6, delivered=1, failed=1)
    j = repos.jobs.get("j1")
    assert (j.segments_total, j.segments_sent, j.segments_delivered, j.segments_failed, j.updated_ts) == (3, 2, 1, 1, 6)
    repos.jobs.record_doorbell("j1", 2, 500)
    assert [x.id for x in repos.jobs.list_due_doorbells(500)] == ["j1"]
    assert repos.jobs.list_due_doorbells(499) == []
    j = repos.jobs.get("j1")
    assert (j.doorbell_attempts, j.next_doorbell_ts) == (2, 500)
    repos.jobs.record_doorbell("j1", 3, None)
    assert repos.jobs.list_due_doorbells(10**9) == []


def test_list_expired_leases(repos, account, device):
    repos.jobs.create(mkjob(account, device, "a", created=1))
    repos.jobs.create(mkjob(account, device, "b", created=2))
    repos.jobs.lease_next(device.id, 100, 50)   # a expires 150
    repos.jobs.lease_next(device.id, 100, 500)  # b expires 600
    assert [j.id for j in repos.jobs.list_expired_leases(149)] == []
    assert [j.id for j in repos.jobs.list_expired_leases(151)] == ["a"]
    assert {j.id for j in repos.jobs.list_expired_leases(700)} == {"a", "b"}


def test_list_stale_queued(repos, account, device):
    repos.jobs.create(mkjob(account, device, "old", created=10))
    repos.jobs.create(mkjob(account, device, "new", created=900))
    assert [j.id for j in repos.jobs.list_stale_queued(1000, 500)] == ["old"]
    assert [j.id for j in repos.jobs.list_queued_for_device(device.id)] == ["old", "new"]


def test_list_jobs_for_account(repos, account, device):
    for i in range(3):
        repos.jobs.create(mkjob(account, device, f"j{i}", created=i))
    assert [j.id for j in repos.jobs.list_for_account(account.id, limit=2)] == ["j2", "j1"]
    assert [j.id for j in repos.jobs.list_for_account(account.id, before_ts=2)] == ["j1", "j0"]


# messages
def ins(repos, account, device, mid="m1", ts=1000, blind="b1", direction="in"):
    return repos.messages.insert_if_new(
        device.id, mid, account_id=account.id, direction=direction, address_enc=b"a",
        address_blind=blind, body_enc=b"body", ts_ms=ts, sim_subscription_id=1)


def test_insert_if_new_dedupes(repos, account, device):
    assert ins(repos, account, device) is True
    assert ins(repos, account, device) is False
    assert len(repos.messages.list_conversation(account.id, "b1")) == 1
    m = repos.messages.get_by_device_msg(device.id, "m1")
    assert repos.messages.get(m.id) == m and m.body_enc == b"body"


def test_message_queries(repos, account, device):
    ins(repos, account, device, "m1", 100, "b1")
    ins(repos, account, device, "m2", 200, "b1", "out")
    ins(repos, account, device, "m3", 300, "b2")
    assert repos.messages.max_device_ts(device.id) == 300
    assert [m.device_msg_id for m in repos.messages.list_conversation(account.id, "b1")] == ["m2", "m1"]
    assert [m.device_msg_id for m in repos.messages.list_conversation(account.id, "b1", before_ts_ms=200)] == ["m1"]
    assert [m.device_msg_id for m in repos.messages.list_for_account(account.id, after_ts_ms=100)] == ["m2", "m3"]
    assert [m.device_msg_id for m in repos.messages.search_recent(account.id, 150)] == ["m3", "m2"]
    assert [m.device_msg_id for m in repos.messages.search_recent(account.id, 0, limit=1)] == ["m3"]


def test_max_device_ts_empty(repos, device):
    assert repos.messages.max_device_ts(device.id) is None


# webhooks
def test_webhook_crud_and_matching(repos, account, device):
    w1 = repos.webhooks.create(Webhook("w1", account.id, "http://x", b"s", ["message.received"]))
    repos.webhooks.create(Webhook("w2", account.id, "http://y", b"s", ["message.sent"], device_id=device.id))
    repos.webhooks.create(Webhook("w3", account.id, "http://z", b"s", ["message.received"], sim_number_blind="blind1", enabled=False))
    repos.webhooks.create(Webhook("w4", account.id, "http://q", b"s", ["message.received"], sim_number_blind="blind1"))
    assert repos.webhooks.get("w1") == w1 and list(w1.events) == ["message.received"]
    assert [w.id for w in repos.webhooks.list_for_account(account.id)] == ["w1", "w2", "w3", "w4"]
    ids = lambda **kw: [w.id for w in repos.webhooks.list_matching(account.id, device.id, **kw)]
    assert ids(event="message.received") == ["w1"]
    assert ids(event="message.received", sim_number_blind="blind1") == ["w1", "w4"]
    assert ids(event="message.sent") == ["w2"]
    repos.webhooks.update(Webhook("w1", account.id, "http://new", b"s2", ["message.sent"], template="t", enabled=False))
    w = repos.webhooks.get("w1")
    assert (w.url, w.secret_enc, list(w.events), w.template, w.enabled) == ("http://new", b"s2", ["message.sent"], "t", False)
    repos.webhooks.delete("w1")
    assert repos.webhooks.get("w1") is None


def test_webhook_deliveries(repos, account):
    repos.webhooks.create(Webhook("w1", account.id, "http://x", b"s", ["e"]))
    repos.webhooks.add_delivery(WebhookDelivery("d1", "w1", "e", b"p", next_attempt_ts=100, created_ts=1))
    repos.webhooks.add_delivery(WebhookDelivery("d2", "w1", "e", b"p", next_attempt_ts=300, created_ts=2))
    assert [d.id for d in repos.webhooks.list_due_deliveries(150)] == ["d1"]
    repos.webhooks.update_delivery("d1", status="delivered", attempt=1, next_attempt_ts=None,
                                   response_status=200, response_prefix="ok")
    d = repos.webhooks.get_delivery("d1")
    assert (d.status, d.attempt, d.response_status, d.response_prefix, d.next_attempt_ts) == ("delivered", 1, 200, "ok", None)
    assert repos.webhooks.list_due_deliveries(150) == []
    assert [d.id for d in repos.webhooks.list_deliveries("w1")] == ["d2", "d1"]


# tokens / pairing / settings
def test_api_tokens(repos, account):
    t = repos.tokens.create(ApiToken("t1", account.id, "hash", ["send", "read"], label="ci", created_ts=1))
    got = repos.tokens.by_hash("hash")
    assert got == t and list(got.scopes) == ["send", "read"] and got.device_id is None
    assert [x.id for x in repos.tokens.list_for_account(account.id)] == ["t1"]
    repos.tokens.revoke("t1")
    assert repos.tokens.get("t1").revoked is True
    assert repos.tokens.by_hash("nope") is None


def test_pairing(repos, account):
    repos.pairing.create(PairingToken("p1", account.id, "ph", "ABC123", 500))
    assert repos.pairing.by_hash("ph").id == "p1" and repos.pairing.by_code("ABC123").id == "p1"
    assert repos.pairing.consume("p1", 600) is False  # expired
    assert repos.pairing.consume("p1", 400) is True
    assert repos.pairing.consume("p1", 400) is False  # single use
    assert repos.pairing.by_hash("ph").used is True
    assert repos.pairing.purge_expired(600) == 1
    assert repos.pairing.by_hash("ph") is None


def test_settings(repos):
    assert repos.settings.get("k") is None and repos.settings.get("k", "d") == "d"
    repos.settings.set("k", "v1")
    repos.settings.set("k", "v2")
    repos.settings.set("j", "x")
    assert repos.settings.get("k") == "v2"
    assert repos.settings.all() == {"k": "v2", "j": "x"}
    repos.settings.delete("k")
    assert repos.settings.get("k") is None


# integrity errors must not be mistaken for duplicates
def test_message_insert_missing_device_raises(repos, account):
    with pytest.raises(IntegrityError):
        repos.messages.insert_if_new("ghost", "m1", account_id=account.id, direction="in",
                                     address_enc=b"a", address_blind="b", body_enc=b"x", ts_ms=1)


def test_job_create_missing_device_raises_not_conflict(repos, account):
    j = Job(id="jx", account_id=account.id, device_id="ghost", to_enc=b"t", to_blind="b",
            text_enc=b"x", idempotency_key="k", created_ts=1, updated_ts=1)
    with pytest.raises(IntegrityError):
        repos.jobs.create(j)


def test_job_create_missing_account_raises(repos, device):
    j = Job(id="jx", account_id="ghost", device_id=device.id, to_enc=b"t", to_blind="b",
            text_enc=b"x", created_ts=1, updated_ts=1)
    with pytest.raises(IntegrityError):
        repos.jobs.create(j)


def test_record_failed_login_unknown_account_noop(repos):
    assert repos.accounts.record_failed_login("ghost") == 0


def test_settings_set_if_absent(repos):
    assert repos.settings.set_if_absent("claim", "a") is True
    assert repos.settings.set_if_absent("claim", "b") is False
    assert repos.settings.get("claim") == "a"


# totp state on accounts
def test_account_totp_state_roundtrip_and_atomic_step(repos):
    a = repos.accounts.create("tt", status="active", now=1)
    assert a.totp_enabled is False and a.totp_secret_enc is None and a.totp_last_step is None
    repos.accounts.begin_totp(a.id, b"\x00enc\xff")
    got = repos.accounts.get(a.id)
    assert got.totp_secret_enc == b"\x00enc\xff" and got.totp_enabled is False
    assert repos.accounts.enable_totp(a.id, expected_secret_enc=b"other", last_step=10,
                                      recovery_hashes='["x"]') is False          # not the pending secret
    assert repos.accounts.get(a.id).totp_enabled is False
    assert repos.accounts.enable_totp(a.id, expected_secret_enc=b"\x00enc\xff", last_step=10,
                                      recovery_hashes='["a","b"]') is True
    assert repos.accounts.enable_totp(a.id, expected_secret_enc=b"\x00enc\xff", last_step=99,
                                      recovery_hashes='["z"]') is False          # already active
    got = repos.accounts.get(a.id)
    assert got.totp_enabled is True and got.totp_last_step == 10 and got.recovery_hashes == '["a","b"]'
    assert repos.accounts.advance_totp_step(a.id, 11) is True
    assert repos.accounts.advance_totp_step(a.id, 11) is False       # replay
    assert repos.accounts.advance_totp_step(a.id, 5) is False        # older
    assert repos.accounts.get(a.id).totp_last_step == 11
    assert repos.accounts.replace_recovery_hashes(a.id, '["a","b"]', '["b"]') is True
    assert repos.accounts.replace_recovery_hashes(a.id, '["a","b"]', '[]') is False   # stale expected
    assert repos.accounts.get(a.id).recovery_hashes == '["b"]'
    repos.accounts.disable_totp(a.id)
    got = repos.accounts.get(a.id)
    assert (got.totp_enabled, got.totp_secret_enc, got.totp_last_step, got.recovery_hashes) == (False, None, None, None)


def test_enable_totp_begin_in_between_cannot_activate_new_secret(repos):
    a = repos.accounts.create("tb", status="active", now=1)
    repos.accounts.begin_totp(a.id, b"secret-1")
    repos.accounts.begin_totp(a.id, b"secret-2")            # another tab restarted enrolment
    assert repos.accounts.enable_totp(a.id, expected_secret_enc=b"secret-1", last_step=1,
                                      recovery_hashes="[]") is False
    got = repos.accounts.get(a.id)
    assert got.totp_enabled is False and got.totp_secret_enc == b"secret-2"


def test_reserve_login_attempt_window_lock_expiry_release_and_clear(repos):
    a = repos.accounts.create("rr", status="active", now=1)
    r = repos.accounts
    for i in range(5):
        assert r.reserve_login_attempt(a.id, 1000, 5, 900) is True
    got = r.get(a.id)
    assert got.failed_logins == 5 and got.locked_until == 1900          # the 5th reservation locks
    assert r.reserve_login_attempt(a.id, 1000, 5, 900) is False
    assert r.get(a.id).failed_logins == 5                                # denied attempts are not counted
    assert r.reserve_login_attempt(a.id, 1900, 5, 900) is True           # lock expired: fresh window
    assert r.get(a.id).failed_logins == 1 and r.get(a.id).locked_until is None
    r.release_login_attempt(a.id, 5)
    assert r.get(a.id).failed_logins == 0
    r.release_login_attempt(a.id, 5)
    assert r.get(a.id).failed_logins == 0                                # floor at zero
    for _ in range(5):
        r.reserve_login_attempt(a.id, 2000, 5, 900)
    r.release_login_attempt(a.id, 5)                                     # refunding the 5th unlocks
    assert r.get(a.id).failed_logins == 4 and r.get(a.id).locked_until is None
    r.clear_login_failures(a.id)
    assert (r.get(a.id).failed_logins, r.get(a.id).locked_until) == (0, None)
    assert r.reserve_login_attempt("ghost", 1, 5, 900) is False


def test_reserve_login_attempt_concurrent_never_exceeds_window(repos):
    import threading
    a = repos.accounts.create("cc", status="active", now=1)
    granted, lock = [], threading.Lock()
    barrier = threading.Barrier(16)

    def worker():
        barrier.wait()
        ok = repos.accounts.reserve_login_attempt(a.id, 1000, 5, 900)
        with lock:
            granted.append(ok)

    ts = [threading.Thread(target=worker) for _ in range(16)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(granted) == 5
    assert repos.accounts.get(a.id).failed_logins == 5 and repos.accounts.get(a.id).locked_until == 1900
