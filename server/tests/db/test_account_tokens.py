"""Account email columns, `account_tokens` and `outbox` repos (run on SQLite; Postgres/MariaDB via TEST_DATABASE_URL)."""
import threading

import pytest

from e2e_helpers import google_link
from smsgw.db.repos import Conflict
from smsgw.mail import normalise_email


def test_normalise_email():
    assert normalise_email("  Bob@Example.COM ") == "bob@example.com"
    for bad in ("", "nope", "a@b", "a b@c.de", "a@b.c\r\nBcc: x@y.z", "@x.com", "a@@x.com", "x" * 250 + "@a.bc", None, 5):
        with pytest.raises(ValueError):
            normalise_email(bad)


def test_account_email_roundtrip_and_case_insensitive_unique(repos):
    a = repos.accounts.create("a", email="Alice@Example.com", now=1)
    assert a.email == "Alice@Example.com" and a.email_norm == "alice@example.com" and a.email_verified is False
    assert repos.accounts.get(a.id) == a
    assert repos.accounts.by_email("ALICE@example.COM").id == a.id
    with pytest.raises(Conflict):
        repos.accounts.create("b", email="alice@EXAMPLE.com")
    # many accounts without an email are fine (NULL is not a duplicate) on every database
    repos.accounts.create("c")
    repos.accounts.create("d")
    assert repos.accounts.by_email("nobody@example.com") is None


def test_set_email_conflict_and_cas_helpers(repos):
    a = repos.accounts.create("a", email="a@example.com")
    b = repos.accounts.create("b", status="invited")
    with pytest.raises(Conflict):
        repos.accounts.set_email(b.id, "A@example.com", verified=True)
    repos.accounts.set_email(b.id, "b@example.com", verified=True)
    got = repos.accounts.get(b.id)
    assert (got.email, got.email_norm, got.email_verified) == ("b@example.com", "b@example.com", True)
    assert repos.accounts.set_status_if(b.id, "invited", "active") is True
    assert repos.accounts.set_status_if(b.id, "invited", "active") is False
    c = repos.accounts.create("c", status="invited")
    assert repos.accounts.delete_if_status(c.id, "active") is False
    assert repos.accounts.delete_if_status(c.id, "invited") is True and repos.accounts.get(c.id) is None
    assert a.id


def test_activate_invited_is_a_single_winner(repos):
    a = repos.accounts.create("a", status="invited", email="a@example.com")
    assert repos.accounts.activate_invited(a.id, password_hash="h", email_verified=False) is True
    got = repos.accounts.get(a.id)
    assert (got.status, got.password_hash, got.email_verified) == ("active", "h", False)
    assert repos.accounts.activate_invited(a.id, password_hash="other", email_verified=True) is False
    assert repos.accounts.get(a.id).password_hash == "h"
    g = repos.accounts.create("g", status="invited", email="g@example.com")
    assert repos.accounts.activate_invited(g.id, password_hash=None, email_verified=True,
                                           google_link=google_link("uid-1", "invitation")) is True
    assert repos.accounts.by_google_uid("uid-1").id == g.id


# ---- account_tokens ----
def test_token_issue_consume_single_use(repos, account):
    t = repos.account_tokens.issue(account.id, "invite", "h1", expires_ts=200, now=100, meta='{"x":1}')
    got = repos.account_tokens.consume("h1", ("invite",), now=150)
    assert got.id == t and got.account_id == account.id and got.kind == "invite" and got.meta == '{"x":1}'
    assert repos.account_tokens.consume("h1", ("invite",), now=150) is None          # used
    assert repos.account_tokens.consume("nope", ("invite",), now=150) is None


def test_token_expiry_boundary_and_wrong_kind(repos, account):
    repos.account_tokens.issue(account.id, "verify_email", "h1", expires_ts=200, now=100)
    assert repos.account_tokens.consume("h1", ("invite",), now=150) is None          # other kind
    assert repos.account_tokens.consume("h1", ("verify_email",), now=200) is None    # expires_ts > now is required
    assert repos.account_tokens.consume("h1", ("verify_email",), now=199) is not None


def test_issuing_invalidates_older_live_token_of_same_account_and_kind(repos, account):
    other = repos.accounts.create("zed", status="active")
    repos.account_tokens.issue(account.id, "invite", "old", expires_ts=900, now=100)
    repos.account_tokens.issue(other.id, "invite", "other-acct", expires_ts=900, now=100)
    repos.account_tokens.issue(account.id, "verify_email", "other-kind", expires_ts=900, now=100)
    repos.account_tokens.issue(account.id, "invite", "new", expires_ts=900, now=110)
    assert repos.account_tokens.consume("old", ("invite",), now=120) is None
    assert repos.account_tokens.consume("new", ("invite",), now=120) is not None
    assert repos.account_tokens.consume("other-acct", ("invite",), now=120) is not None
    assert repos.account_tokens.consume("other-kind", ("verify_email",), now=120) is not None


def test_revoke_and_delete_for_account(repos, account):
    repos.account_tokens.issue(account.id, "invite", "h", expires_ts=900, now=100)
    repos.account_tokens.revoke(account.id, "invite", now=101)
    assert repos.account_tokens.consume("h", ("invite",), now=102) is None
    repos.account_tokens.issue(account.id, "invite", "h2", expires_ts=900, now=103)
    repos.account_tokens.delete_for_account(account.id)
    assert repos.account_tokens.consume("h2", ("invite",), now=104) is None


def test_concurrent_consume_has_exactly_one_winner(repos, account):
    repos.account_tokens.issue(account.id, "totp_recover", "race", expires_ts=900, now=100)
    wins, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        wins.append(repos.account_tokens.consume("race", ("totp_recover",), now=120) is not None)

    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 1


def test_token_deleted_with_account(repos):
    a = repos.accounts.create("tmp", status="invited")
    repos.account_tokens.issue(a.id, "invite", "h", expires_ts=900, now=100)
    repos.account_tokens.delete_for_account(a.id)
    repos.accounts.delete_if_status(a.id, "invited")
    assert repos.account_tokens.consume("h", ("invite",), now=101) is None


# ---- outbox ----
def test_outbox_claim_retry_and_fail(repos):
    oid = repos.outbox.add(b"blob", now=100)
    assert repos.outbox.due(99) == []
    [row] = repos.outbox.due(100)
    assert (row.id, row.payload_enc, row.attempts, row.status) == (oid, b"blob", 0, "pending")
    assert repos.outbox.claim(oid, expected_next_ts=100, new_next_ts=220) is True
    assert repos.outbox.claim(oid, expected_next_ts=100, new_next_ts=999) is False     # lost the race
    assert repos.outbox.due(200) == [] and len(repos.outbox.due(220)) == 1
    repos.outbox.retry_at(oid, 400)
    assert repos.outbox.due(399) == [] and repos.outbox.due(400)[0].attempts == 1
    repos.outbox.fail(oid)
    assert repos.outbox.due(10_000) == []
    assert repos.outbox.get(oid).status == "failed" and repos.outbox.get(oid).payload_enc == b""
    repos.outbox.delete(oid)
    assert repos.outbox.get(oid) is None


def test_reclaim_email_and_purge_stale_repo_ops(repos):
    u = repos.accounts.create("u", status="unverified", email="u@example.com", now=100)
    act = repos.accounts.create("act", status="active", email="a@example.com", now=100)
    young = repos.accounts.create("y", status="unverified", email="y@example.com", now=500)
    repos.account_tokens.issue(u.id, "verify_email", "hu", expires_ts=10**9, now=100)
    assert repos.accounts.reclaim_email("a@example.com", ("unverified", "rejected"), 10**9) is False   # active: never
    assert repos.accounts.reclaim_email("y@example.com", ("unverified", "rejected"), 499) is False     # too young
    assert repos.accounts.reclaim_email("u@example.com", ("unverified", "rejected"), 400) is True
    assert repos.accounts.get(u.id) is None and repos.account_tokens.consume("hu", ("verify_email",), now=101) is None
    rej = repos.accounts.create("r", status="rejected", email="r@example.com", now=1)
    assert repos.accounts.purge_stale(unverified_before=499) == (0, 1)
    assert repos.accounts.get(rej.id).email_norm is None and repos.accounts.get(act.id).email_norm == "a@example.com"
    assert repos.accounts.purge_stale(unverified_before=500) == (1, 0)
    assert repos.accounts.get(young.id) is None


# ---- fix round 2: never touch accounts that were ever active or have data ----
from smsgw.db.repos import Device  # noqa: E402


def _dev(repos, acct, did):
    repos.devices.create(Device(id=did, account_id=acct.id, name="P", created_ts=1))


def test_activated_ts_is_set_once_when_an_account_first_becomes_active(repos):
    p = repos.accounts.create("p", status="pending", now=10)
    assert repos.accounts.get(p.id).activated_ts is None
    repos.accounts.set_status(p.id, "active")
    first = repos.accounts.get(p.id).activated_ts
    assert first is not None
    repos.accounts.set_status(p.id, "disabled")
    repos.accounts.set_status(p.id, "active")
    assert repos.accounts.get(p.id).activated_ts == first
    assert repos.accounts.create("a", status="active", now=7).activated_ts == 7
    u = repos.accounts.create("u", status="unverified", now=5)
    assert repos.accounts.set_status_if(u.id, "unverified", "active")
    assert repos.accounts.get(u.id).activated_ts is not None
    i = repos.accounts.create("i", status="invited", now=5)
    repos.accounts.activate_invited(i.id, password_hash="h", email_verified=False)
    assert repos.accounts.get(i.id).activated_ts is not None


def test_reclaim_and_purge_never_touch_active_disabled_invited_or_used_accounts(repos):
    far = 10**9
    dis = repos.accounts.create("dis", status="disabled", email="dis@example.com", now=1)
    _dev(repos, dis, "d-dis")
    ever = repos.accounts.create("ever", status="active", email="ever@example.com", password_hash="h", now=1)
    repos.accounts.set_status(ever.id, "rejected")                        # legacy: a disabled-by-reject account
    rej_dev = repos.accounts.create("rejdev", status="rejected", email="rd@example.com", now=1)
    _dev(repos, rej_dev, "d-rej")
    inv = repos.accounts.create("inv", status="invited", email="inv@example.com", now=1)
    squat = repos.accounts.create("squat", status="rejected", email="sq@example.com", now=1)
    for e in ("dis", "ever", "rd", "inv"):
        assert repos.accounts.reclaim_email(e + "@example.com", ("unverified", "rejected", "disabled", "active", "invited"), far) is False
    assert repos.accounts.get(dis.id) and repos.accounts.get(ever.id) and repos.accounts.get(rej_dev.id) and repos.accounts.get(inv.id)
    assert repos.accounts.purge_stale(unverified_before=far) == (0, 1)       # only the never-active squatter's email
    assert repos.accounts.get(squat.id).email_norm is None
    for a, e in ((dis, "dis"), (ever, "ever"), (rej_dev, "rd")):
        assert repos.accounts.get(a.id).email_norm == e + "@example.com"
    assert repos.accounts.get(dis.id).status == "disabled"
    assert repos.devices.get("d-dis") and repos.devices.get("d-rej")        # nothing cascaded
    assert repos.accounts.reclaim_email("sq@example.com", ("rejected",), far) is False   # email already cleared
    squat2 = repos.accounts.create("squat2", status="rejected", email="sq2@example.com", now=1)
    assert repos.accounts.reclaim_email("sq2@example.com", ("rejected",), far) is True
    assert repos.accounts.get(squat2.id) is None


def test_unconsume_restores_a_burned_token(repos, account):
    repos.account_tokens.issue(account.id, "invite", "h", expires_ts=900, now=100)
    t = repos.account_tokens.consume_live_for_account(account.id, "invite", 150)
    assert repos.account_tokens.consume("h", ("invite",), now=151) is None
    repos.account_tokens.unconsume(t.id)
    assert repos.account_tokens.consume("h", ("invite",), now=152) is not None


def test_migration_0005_converts_rejected_accounts_with_data_to_disabled(db_url):
    from alembic import command
    from sqlalchemy import text
    from smsgw.db.engine import alembic_config, make_engine
    cfg = alembic_config(db_url)
    command.upgrade(cfg, "0004")
    eng = make_engine(db_url)
    with eng.begin() as c:
        for i, (name, status) in enumerate([("act", "active"), ("rejdev", "rejected"), ("rejnone", "rejected"),
                                            ("pend", "pending")]):
            c.execute(text("insert into accounts (id, username, role, status, failed_logins, created_ts, totp_enabled,"
                           " email_verified) values (:i, :u, 'user', :s, 0, 50, false, false)"),
                      {"i": f"id{i}", "u": name, "s": status})
        c.execute(text("insert into devices (id, account_id, name, status, offline_notified, created_ts)"
                       " values ('dv', 'id1', 'P', 'active', false, 1)"))
    command.upgrade(cfg, "head")
    with eng.connect() as c:
        rows = {r[0]: (r[1], r[2]) for r in c.execute(text("select username, status, activated_ts from accounts"))}
    eng.dispose()
    assert rows["act"] == ("active", 50) and rows["rejdev"] == ("disabled", 50)
    assert rows["rejnone"] == ("rejected", None) and rows["pend"] == ("pending", None)


def test_live_peek_and_consume_by_id(repos):
    a = repos.accounts.create("a", status="invited", email="a@example.com", now=1)
    tid = repos.account_tokens.issue(a.id, "invite", "h1", expires_ts=100, now=1)
    t = repos.account_tokens
    assert t.live_by_hash("h1", ("invite",), 50).id == tid and t.live_by_hash("h1", ("invite",), 50).id == tid   # peek: no use
    assert t.live_by_hash("h1", ("verify_email",), 50) is None and t.live_by_hash("h1", ("invite",), 100) is None
    assert t.live_by_id(tid, "invite", 50).id == tid and t.live_by_id(tid, "verify_email", 50) is None
    assert t.consume_by_id(tid, "verify_email", 50) is None and t.consume_by_id(tid, "invite", 100) is None
    won = t.consume_by_id(tid, "invite", 50)
    assert won.id == tid and won.used_ts == 50
    assert t.consume_by_id(tid, "invite", 50) is None and t.live_by_id(tid, "invite", 50) is None
    t.unconsume(tid)
    assert t.live_by_id(tid, "invite", 50) is not None
    new = t.issue(a.id, "invite", "h2", expires_ts=100, now=2)             # a replacement kills the old token
    assert t.live_by_id(tid, "invite", 50) is None and t.live_by_id(new, "invite", 50) is not None


def test_consume_by_id_has_one_winner_under_concurrency(repos):
    a = repos.accounts.create("a", status="invited", email="a@example.com", now=1)
    tid = repos.account_tokens.issue(a.id, "invite", "h1", expires_ts=100, now=1)
    out, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        out.append(repos.account_tokens.consume_by_id(tid, "invite", 5) is not None)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out.count(True) == 1


def test_unconsume_if_latest_only_when_no_newer_live_token(repos, account):
    t = repos.account_tokens
    t.issue(account.id, "invite", "h1", expires_ts=900, now=100)
    won = t.consume_live_for_account(account.id, "invite", 150)
    assert t.unconsume_if_latest(won.id, account.id, "invite", 151) is True        # nothing newer: restored
    assert t.live_by_id(won.id, "invite", 152) is not None
    won = t.consume_by_id(won.id, "invite", 153)
    new = t.issue(account.id, "invite", "h2", expires_ts=900, now=154)             # an admin Resend
    assert t.unconsume_if_latest(won.id, account.id, "invite", 155) is False       # a newer live token exists: stays dead
    assert t.live_by_id(won.id, "invite", 156) is None and t.live_by_id(new, "invite", 156) is not None
    # a newer token of ANOTHER kind does not block, and an expired newer one does not either
    t.revoke(account.id, "invite", 160)
    t.issue(account.id, "invite", "h3", expires_ts=170, now=161)
    assert t.unconsume_if_latest(won.id, account.id, "invite", 200) is True        # h3 expired at 170
    assert t.live_by_id(won.id, "invite", 201) is not None
    # wrong account / kind: no-op
    t.consume_by_id(won.id, "invite", 202)
    assert t.unconsume_if_latest(won.id, "other", "invite", 203) is False
    assert t.unconsume_if_latest(won.id, account.id, "verify", 203) is False
    assert t.live_by_id(won.id, "invite", 204) is None
