"""Migration 0024_google_links and the Google link repository, on SQLite and (TEST_DATABASE_URL) PostgreSQL / MariaDB."""
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from smsgw.db import schema as s
from smsgw.db.engine import alembic_config, make_engine, run_migrations
from smsgw.db.repos import Conflict, GoogleLink


def _link(i, uid, account_id="", via="profile", ts=1000):
    return GoogleLink(id=str(i) * 32, account_id=account_id, uid=uid, via=via, linked_ts=ts, email_enc=b"x")


def test_upgrade_creates_and_downgrade_drops_the_table(db_url):
    command.upgrade(alembic_config(db_url), "0022")
    eng = make_engine(db_url)
    assert "google_links" not in inspect(eng).get_table_names()
    run_migrations(db_url)
    insp = inspect(eng)
    assert "google_links" in insp.get_table_names()
    with eng.connect() as c:
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    assert [d for d in diffs if "google_links" in repr(d)] == []
    command.downgrade(alembic_config(db_url), "0022")
    assert "google_links" not in inspect(eng).get_table_names()
    eng.dispose()


def test_add_list_touch_and_limits(repos, account):
    gl = repos.google_links
    assert gl.add(_link(1, "u1", account.id), limit=2) == "ok"
    assert gl.add(_link(2, "u1", account.id), limit=2) == "taken"              # same uid, same account
    bob = repos.accounts.create("bob", status="active", now=1)
    assert gl.add(_link(3, "u1", bob.id), limit=2) == "taken"                  # same uid, other account
    assert gl.add(_link(4, "u2", account.id, ts=1001), limit=2) == "ok"
    assert gl.add(_link(5, "u3", account.id), limit=2) == "limit"
    assert gl.add(_link(6, "u4", "n" * 32), limit=2) == "not_found"
    assert [x.uid for x in gl.list_for_account(account.id)] == ["u1", "u2"]
    assert repos.accounts.get(account.id).google_link_count == 2 and repos.accounts.get(account.id).google_linked
    assert repos.accounts.get(bob.id).google_linked is False
    assert repos.accounts.by_google_uid("u2").id == account.id and repos.accounts.by_google_uid("zz") is None
    gl.touch("1" * 32, 5000)
    assert gl.get("1" * 32).last_used_ts == 5000 and gl.by_uid("u1").account_id == account.id


def test_remove_guards_the_last_way_in(repos):
    gl = repos.google_links
    nopw = repos.accounts.create("g", status="active", now=1)
    pw = repos.accounts.create("p", status="active", password_hash="h", now=1)
    adm = repos.accounts.create("a", role="admin", status="active", password_hash="h", now=1)
    for i, (a, uid) in enumerate(((nopw, "n1"), (nopw, "n2"), (pw, "p1"), (adm, "a1")), start=1):
        assert gl.add(_link(i, uid, a.id), limit=5) == "ok"
    assert gl.remove(nopw.id, "3" * 32, keep_last_for_users=False) == "not_found"       # not this account's link
    assert gl.remove(nopw.id, "1" * 32, keep_last_for_users=False) == "ok"
    assert gl.remove(nopw.id, "2" * 32, keep_last_for_users=False) == "last_method"     # no password, last link
    assert gl.remove(pw.id, "3" * 32, keep_last_for_users=True) == "last_method"        # Google sign-in required
    assert gl.remove(adm.id, "4" * 32, keep_last_for_users=True) == "ok"                # administrators keep the password
    assert gl.remove(pw.id, "3" * 32, keep_last_for_users=False) == "ok"
    assert [x.uid for x in gl.list_all()] == ["n2"]


def test_account_create_and_activation_write_the_link_atomically(repos):
    a = repos.accounts.create("firebase:u1", status="active", google_link=_link(1, "u1", via="signup"))
    assert a.google_link_count == 1 and repos.google_links.by_uid("u1").account_id == a.id
    with pytest.raises(Conflict):
        repos.accounts.create("firebase:u1b", status="active", google_link=_link(2, "u1"))
    assert repos.accounts.by_username("firebase:u1b") is None                   # nothing written
    inv = repos.accounts.create("ivy", status="invited", email="ivy@example.com", now=1)
    with pytest.raises(Conflict):
        repos.accounts.activate_invited(inv.id, password_hash=None, email_verified=True, google_link=_link(3, "u1"))
    assert repos.accounts.get(inv.id).status == "invited"                       # rolled back with the link
    assert repos.accounts.activate_invited(inv.id, password_hash=None, email_verified=True,
                                           google_link=_link(4, "u9", via="invitation")) is True
    assert repos.accounts.by_google_uid("u9").id == inv.id
    assert repos.accounts.activate_invited(inv.id, password_hash=None, email_verified=True,
                                           google_link=_link(5, "u8")) is False   # no longer invited: no link either
    assert repos.google_links.by_uid("u8") is None
    repos.accounts.delete(inv.id)
    assert repos.google_links.by_uid("u9") is None                              # cascades
