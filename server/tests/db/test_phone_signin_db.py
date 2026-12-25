"""Migration 0016_phone_signin and LoginRequestRepo, on SQLite and (TEST_DATABASE_URL) PostgreSQL / MariaDB."""
import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, insert, select

from smsgw.crypto.envelope import EnvelopeCrypto
from smsgw.db import schema as s
from smsgw.db.engine import alembic_config, make_engine, run_migrations
from smsgw.db.repos import Conflict, Device, LoginRequest, LoginTarget, NumberConflict, Sim
from smsgw.db.sql_repos import build_repos

MASTER = bytes(range(32))
NEW = {"login_requests", "login_request_targets"}


def _req(rid, account_id=None, status="pending", created=1000, rings=1, ident=None):
    return LoginRequest(id=rid, client="web", poll_secret_hash="a" * 64, number=47, via="email", status=status,
                        requester_ip="203.0.113.7", created_ts=created, expires_ts=created + 120, account_id=account_id,
                        rings=rings, last_ring_ts=created, ident_bidx=ident)


def test_fresh_database_has_the_new_schema(engine):
    insp = inspect(engine)
    assert NEW <= set(insp.get_table_names())
    cols = {c["name"] for c in insp.get_columns("accounts")}
    assert {"mobile_enc", "mobile_bidx", "phone_auth_suspended_until"} <= cols
    assert "login_bidx" in {c["name"] for c in insp.get_columns("sims")}
    with engine.connect() as c:
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    ours = [d for d in diffs if any(n in repr(d) for n in ("login_request", "mobile_", "login_bidx", "phone_auth"))]
    assert ours == [], ours


def test_upgrade_from_0015_backfills_and_downgrade_roundtrips(db_url):
    cfg = alembic_config(db_url)
    command.upgrade(cfg, "0015")
    eng = make_engine(db_url)
    crypto = EnvelopeCrypto(MASTER)
    with eng.begin() as c:
        c.execute(insert(s.accounts).values(id="a" * 32, username="alice", role="user", status="active",
                                                       created_ts=1))
        c.execute(s.devices.insert().values(id="d" * 32, account_id="a" * 32, name="p", status="active", created_ts=1))
        for i, num in enumerate(("0412 345 678", None, "garbage")):
            c.execute(s.sims.insert().values(id=str(i) * 32, device_id="d" * 32, subscription_id=i + 1,
                                             number_enc=crypto.encrypt(num.encode(), b"d" * 32) if num else None,
                                             is_default=i == 0))
    run_migrations(db_url, master_key=MASTER, region="AU")
    with eng.connect() as c:
        rows = dict(c.execute(select(s.sims.c.subscription_id, s.sims.c.login_bidx)).all())
    assert rows == {1: crypto.login_bidx("+61412345678"), 2: None, 3: None}
    command.downgrade(alembic_config(db_url), "0015")
    assert not NEW & set(inspect(eng).get_table_names())
    assert "login_bidx" not in {c["name"] for c in inspect(eng).get_columns("sims")}
    run_migrations(db_url)                                            # without the key: columns come back, no backfill
    with eng.connect() as c:
        # (SQLite's batch downgrade recreates `accounts`, which cascades; the other backends keep the rows)
        assert set(c.execute(select(s.sims.c.login_bidx)).scalars()) <= {None}
    eng.dispose()


def test_login_request_repo(repos, account, device):
    r = repos.login_requests
    t = LoginTarget(request_id="r1", device_id=device.id, state_hash="b" * 64, state_enc=b"x")
    assert r.create(_req("r1", account.id, ident="e" * 64), [t]) == []
    assert r.create(_req("p1", ident="p" * 64), []) == []                       # phantom: no account, no targets
    assert r.count_pending(1001) == 2 and r.count_pending(1120) == 0
    assert r.pending_for_device(device.id, 1001)[0].id == "r1"
    # supersession is per identifier, phantom or real (review H1): a phantom supersedes the earlier phantom
    assert r.create(_req("p0", ident="p" * 64, created=1001), []) == []
    assert r.get("p1").status == "superseded" and r.get("p0").status == "pending"
    # a real start by another identifier of the account retires r1 on the phones only: still pending, target used
    t2 = LoginTarget(request_id="r2", device_id=device.id, state_hash="c" * 64, state_enc=b"y")
    assert r.create(_req("r2", account.id, created=1010, ident="m" * 64), [t2]) == ["r1"]
    assert r.get("r1").status == "pending" and r.targets("r1")[0].used is True
    assert [x.id for x in r.pending_for_device(device.id, 1011)] == ["r2"]
    # a phantom start for r1's identifier supersedes it (and returns it for auth_resolved), r2 is untouched
    assert r.create(_req("p3", created=1011, ident="e" * 64), []) == ["r1"]
    assert r.get("r1").status == "superseded" and r.get("r2").status == "pending"
    assert r.transition("r2", ("pending",), "approved", uv=False, decided_ts=1011)
    assert not r.transition("r2", ("pending",), "denied")                       # CAS
    assert r.get("r2").uv is False
    assert r.mark_target_used("r2", device.id) and not r.mark_target_used("r2", device.id)
    assert r.targets("r2")[0].used is True
    assert not r.ring("r2", 1100, 30, 3)                                        # not pending
    assert r.ring("p0", 1031, 30, 3) and not r.ring("p0", 1040, 30, 3)          # cooldown
    assert r.get("p0").rings == 2
    assert r.count_recent(account.id, 0) == (2, 0)
    assert r.transition("r1", ("superseded",), "denied", decided_ts=1012)
    assert r.count_recent(account.id, 0) == (2, 1)
    assert r.purge_before(1005) == 3 and r.get("r1") is None and r.get("r2") is not None
    repos.devices.delete(device.id)
    assert r.targets("r2") == []                                                 # cascades with the device


def test_account_mobile_unique_and_sim_lookup(repos, account):
    other = repos.accounts.create("bob", status="active")
    repos.accounts.set_mobile(account.id, b"enc", "x" * 64)
    with pytest.raises(NumberConflict) as e:                                    # Task 74b: one account per number
        repos.accounts.set_mobile(other.id, b"enc", "x" * 64)
    assert [(h.account_id, h.via) for h in e.value.holders] == [(account.id, "mobile")]
    repos.accounts.set_mobile(other.id, None, None)                             # many NULLs are fine
    repos.accounts.set_mobile(account.id, None, None)
    assert repos.accounts.ids_by_mobile_bidx("x" * 64) == []
    d1 = repos.devices.create(Device(id="d1", account_id=account.id, name="a"), [Sim("d1", 1, login_bidx="y" * 64)])
    repos.devices.create(Device(id="d2", account_id=other.id, name="b", status="revoked"), [Sim("d2", 1, login_bidx="y" * 64)])
    assert repos.accounts.ids_by_sim_bidx("y" * 64) == [account.id]             # a revoked device does not count
    assert d1.id == "d1"
    repos.accounts.set_phone_auth_suspended(account.id, 5000)
    assert repos.accounts.get(account.id).phone_auth_suspended_until == 5000


def test_account_delete_cascades_requests(repos, account):
    repos.login_requests.create(_req("r9", account.id), [])
    repos.accounts.delete(account.id)
    assert repos.login_requests.get("r9") is None
