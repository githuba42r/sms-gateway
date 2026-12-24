"""Account email columns, `account_tokens` and `outbox` repos (run on SQLite; Postgres/MariaDB via TEST_DATABASE_URL)."""
import threading

import pytest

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
    assert repos.accounts.activate_invited(a.id, password_hash="h", external_id=None, email_verified=False) is True
    got = repos.accounts.get(a.id)
    assert (got.status, got.password_hash, got.email_verified) == ("active", "h", False)
    assert repos.accounts.activate_invited(a.id, password_hash="other", external_id=None, email_verified=True) is False
    assert repos.accounts.get(a.id).password_hash == "h"
    g = repos.accounts.create("g", status="invited", email="g@example.com")
    assert repos.accounts.activate_invited(g.id, password_hash=None, external_id="uid-1", email_verified=True) is True
    assert repos.accounts.by_external_id("uid-1").id == g.id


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
