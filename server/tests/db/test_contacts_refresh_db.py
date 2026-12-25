"""Migration 0021_contacts_refresh and the refresh repository methods, on SQLite and (TEST_DATABASE_URL) PostgreSQL / MariaDB."""
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, insert, select

from smsgw.db import schema as s
from smsgw.db.engine import alembic_config, make_engine, run_migrations
from smsgw.db.repos import Device
from smsgw.db.sql_repos import build_repos


def test_upgrade_from_0020_keeps_sync_rows(db_url):
    command.upgrade(alembic_config(db_url), "0020")
    eng = make_engine(db_url)
    with eng.begin() as c:
        c.execute(insert(s.accounts).values(id="a" * 32, username="alice", role="user", status="active", created_ts=1))
        c.execute(s.devices.insert().values(id="d" * 32, account_id="a" * 32, name="p", status="active", created_ts=1))
        c.execute(s.contact_syncs.insert().values(device_id="d" * 32, sync_id="s" * 8, started_ts=1, updated_ts=2,
                                                  last_complete_ts=2, count=5))
    run_migrations(db_url)
    assert "refresh_ring_ts" in {c["name"] for c in inspect(eng).get_columns("contact_syncs")}
    with eng.connect() as c:
        row = c.execute(select(s.contact_syncs)).one()
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    assert row.count == 5 and row.refresh_ring_ts is None
    assert [d for d in diffs if "refresh_ring_ts" in repr(d) or "contact_syncs" in repr(d)] == []
    eng.dispose()


def _sync(engine, device_id, last, ring=None):
    with engine.begin() as c:
        c.execute(s.contact_syncs.insert().values(device_id=device_id, sync_id="s" * 8, started_ts=1, updated_ts=last,
                                                  last_complete_ts=last, count=1, refresh_ring_ts=ring))


def test_candidates_and_claim(repos, account):
    eng = repos.contacts.engine
    for did, status, fcm in (("1" * 32, "active", "f1"), ("2" * 32, "active", "f2"), ("3" * 32, "blocked", "f3"),
                             ("4" * 32, "active", None), ("5" * 32, "active", "f5"), ("6" * 32, "unreachable", "f6")):
        repos.devices.create(Device(id=did, account_id=account.id, name=did[:4], status=status, fcm_token=fcm, created_ts=1))
    _sync(eng, "1" * 32, 100)
    _sync(eng, "2" * 32, 50, ring=900)                 # rung recently: outstanding
    _sync(eng, "3" * 32, 10)
    _sync(eng, "4" * 32, 10)
    _sync(eng, "5" * 32, 500)                          # not old enough
    _sync(eng, "6" * 32, 10)
    got = [x.device_id for x in repos.contacts.refresh_candidates(200, 800, 10)]
    assert got == ["1" * 32]
    assert [x.device_id for x in repos.contacts.refresh_candidates(600, 1000, 10)] == ["2" * 32, "1" * 32, "5" * 32]
    assert len(repos.contacts.refresh_candidates(600, 1000, 2)) == 2
    assert repos.contacts.claim_refresh_ring("1" * 32, 1000, 800) is True
    assert repos.contacts.claim_refresh_ring("1" * 32, 1001, 800) is False          # already claimed
    assert repos.contacts.refresh_candidates(200, 800, 10) == []
    repos.contacts.note_ring("7" * 32, 5)                                            # no sync row: nothing, no error
    repos.accounts.set_status(account.id, "disabled")
    assert repos.contacts.refresh_candidates(10 ** 9, 10 ** 9, 10) == []
