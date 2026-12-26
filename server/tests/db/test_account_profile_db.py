"""Migration 0025_account_display_name and AccountRepo.update_profile, on SQLite and (TEST_DATABASE_URL) PostgreSQL / MariaDB."""
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from smsgw.db import schema as s
from smsgw.db.engine import alembic_config, make_engine, run_migrations
from smsgw.db.repos import Conflict, EmailTaken
from smsgw.identity import AccountService


def _columns(eng):
    return {c["name"] for c in inspect(eng).get_columns("accounts")}


def test_upgrade_adds_and_downgrade_drops_the_column(db_url):
    command.upgrade(alembic_config(db_url), "0024")
    eng = make_engine(db_url)
    assert "display_name" not in _columns(eng)
    run_migrations(db_url)
    assert "display_name" in _columns(eng)
    with eng.connect() as c:
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    assert [d for d in diffs if "display_name" in repr(d)] == []
    command.downgrade(alembic_config(db_url), "0024")
    assert "display_name" not in _columns(eng)
    eng.dispose()


def test_update_profile_changes_only_the_fields_passed(repos, account):
    assert account.display_name is None
    assert repos.accounts.update_profile(account.id, display_name="Alice A.") is True
    a = repos.accounts.get(account.id)
    assert a.display_name == "Alice A." and a.username == "alice" and a.email is None
    assert repos.accounts.update_profile(account.id, username="alice2") is True
    a = repos.accounts.get(account.id)
    assert a.username == "alice2" and a.display_name == "Alice A."
    assert repos.accounts.update_profile(account.id, display_name=None) is True
    assert repos.accounts.get(account.id).display_name is None
    assert repos.accounts.update_profile("n" * 32, display_name="x") is False
    assert repos.accounts.update_profile(account.id) is True                  # nothing to change


def test_update_profile_conflicts_write_nothing(repos, account):
    repos.accounts.create("bob", status="active", now=1)
    with pytest.raises(Conflict) as e:
        repos.accounts.update_profile(account.id, username="bob", display_name="Changed")
    assert not isinstance(e.value, EmailTaken)
    a = repos.accounts.get(account.id)
    assert (a.username, a.display_name) == ("alice", None)


@pytest.mark.parametrize("raw,want", [(None, None), ("", None), ("   ", None), ("  Ann  ", "Ann"), ("x" * 100, "x" * 100),
                                      ("Zoë 👩‍💻", "Zoë 👩‍💻"), ("<b>Ann</b>", "<b>Ann</b>")])
def test_display_name_rule(raw, want):
    assert AccountService.check_display_name(raw) == want


@pytest.mark.parametrize("raw", ["x" * 101, "a\nb", "a\tb", "a\x00b", "a\u2028b", "a\u202eb", "a\u2066b", 5, ["x"]])
def test_display_name_rule_refuses(raw):
    with pytest.raises(ValueError):
        AccountService.check_display_name(raw)


@pytest.mark.parametrize("raw", ["", "  ", None, 7, "x" * 151, "firebase:abc", "FireBase:abc"])
def test_username_rule_refuses(raw):
    with pytest.raises(ValueError):
        AccountService.check_username(raw)


def test_username_rule_trims():
    assert AccountService.check_username("  bob ") == "bob" and AccountService.check_username("x" * 150) == "x" * 150
