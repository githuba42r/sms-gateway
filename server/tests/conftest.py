import os

import pytest
from sqlalchemy import inspect, text

from smsgw.db.engine import make_engine, run_migrations
from smsgw.db.schema import metadata
from smsgw.db.sql_repos import build_repos


def _reset(engine):
    with engine.begin() as c:
        if engine.dialect.name == "mysql":
            c.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        metadata.drop_all(c)
        c.execute(text("DROP TABLE IF EXISTS alembic_version"))
        if engine.dialect.name == "mysql":
            c.execute(text("SET FOREIGN_KEY_CHECKS=1"))


@pytest.fixture
def db_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    eng = make_engine(url)
    _reset(eng)
    eng.dispose()
    return url


@pytest.fixture
def engine(db_url):
    run_migrations(db_url)
    eng = make_engine(db_url)
    yield eng
    eng.dispose()


@pytest.fixture
def repos(engine):
    return build_repos(engine)


@pytest.fixture
def account(repos):
    return repos.accounts.create("alice", status="active", now=1000)


@pytest.fixture
def device(repos, account):
    from smsgw.db.repos import Device
    return repos.devices.create(Device(id="dev1", account_id=account.id, name="Pixel", created_ts=1000))
