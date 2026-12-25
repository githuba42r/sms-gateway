"""Migration 0020_extension_oauth on SQLite and (TEST_DATABASE_URL) PostgreSQL / MariaDB: schema matches, earlier phone-issued
extension tokens are revoked, every row is kind api, codes redeem atomically at the repository level."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, insert, select

from smsgw.db import schema as s
from smsgw.db.engine import alembic_config, make_engine, run_migrations
from smsgw.db.repos import ApiToken, OAuthCode
from smsgw.db.sql_repos import build_repos


def test_upgrade_from_0019(db_url):
    command.upgrade(alembic_config(db_url), "0019")
    eng = make_engine(db_url)
    old = sa.table("api_tokens", sa.column("id"), sa.column("account_id"), sa.column("token_hash"), sa.column("scopes", sa.JSON),
                   sa.column("label"), sa.column("revoked", sa.Boolean), sa.column("created_ts"))
    with eng.begin() as c:
        c.execute(insert(s.accounts).values(id="a" * 32, username="alice", role="user", status="active", created_ts=1))
        for i, label in enumerate(("Browser extension (Firefox on Linux)", "Browser extension", "ci", None)):
            c.execute(insert(old).values(id=str(i) * 32, account_id="a" * 32, token_hash=str(i) * 64, scopes=["read"],
                                         label=label, revoked=False, created_ts=1))
    run_migrations(db_url)
    insp = inspect(eng)
    assert "oauth_codes" in insp.get_table_names()
    assert {"bound_key", "kind"} <= {c["name"] for c in insp.get_columns("api_tokens")}
    with eng.connect() as c:
        rows = {r.label: r for r in c.execute(select(s.api_tokens))}
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    assert rows["Browser extension (Firefox on Linux)"].revoked and rows["Browser extension"].revoked
    assert not rows["ci"].revoked and not rows[None].revoked
    assert {r.kind for r in rows.values()} == {"api"} and all(r.bound_key is None for r in rows.values())
    assert [d for d in diffs if any(n in repr(d) for n in ("oauth_codes", "bound_key", "'kind'"))] == []
    eng.dispose()


def test_redeem_is_single_use_and_reuse_revokes(repos, account):
    repos.oauth_codes.create(OAuthCode(id="c" * 32, code_hash="h" * 64, account_id=account.id, code_challenge="x" * 43,
                                       key_thumbprint="t" * 43, redirect_uri="https://a/", scopes="read send",
                                       expires_ts=2000, created_ts=1000))
    tok = ApiToken(id="t" * 32, account_id=account.id, token_hash="z" * 64, scopes=("read",), created_ts=1000, kind="extension",
                   bound_key="k")
    outcome, code, t = repos.oauth_codes.redeem("h" * 64, 1500, lambda c: tok)
    assert outcome == "issued" and t.id == tok.id and repos.tokens.get(tok.id).kind == "extension"
    assert repos.oauth_codes.get_by_hash("h" * 64).token_id == tok.id
    outcome, code, revoked = repos.oauth_codes.redeem("h" * 64, 1501, lambda c: tok)
    assert outcome == "reused" and revoked == tok.id and repos.tokens.get(tok.id).revoked
    assert repos.oauth_codes.redeem("nope", 1500, lambda c: tok)[0] == "invalid"
    repos.oauth_codes.create(OAuthCode(id="d" * 32, code_hash="i" * 64, account_id=account.id, code_challenge="x" * 43,
                                       key_thumbprint="t" * 43, redirect_uri="https://a/", scopes="read",
                                       expires_ts=2000, created_ts=1000))
    assert repos.oauth_codes.redeem("i" * 64, 2000, lambda c: tok)[0] == "invalid"          # expired
    assert repos.oauth_codes.redeem("i" * 64, 1500, lambda c: None)[0] == "invalid"         # refused: burnt
    assert repos.oauth_codes.redeem("i" * 64, 1500, lambda c: tok)[0] == "reused"
    assert repos.oauth_codes.purge_before(1001) == 2


def test_upgrade_0022_adds_the_phone_grant_columns(db_url):
    """0022_oauth_phone_grant (spec §9.1): login_requests.code_challenge / key_thumbprint, nullable; existing rows keep NULL."""
    command.upgrade(alembic_config(db_url), "0021")
    eng = make_engine(db_url)
    with eng.begin() as c:
        c.execute(insert(s.accounts).values(id="a" * 32, username="alice", role="user", status="active", created_ts=1))
        old = sa.table("login_requests", sa.column("id"), sa.column("client"), sa.column("poll_secret_hash"),
                       sa.column("number"), sa.column("via"), sa.column("status"), sa.column("requester_ip"),
                       sa.column("created_ts"), sa.column("expires_ts"))
        c.execute(insert(old).values(id="r" * 22, client="web", poll_secret_hash="h" * 64, number=42, via="email",
                                     status="pending", requester_ip="127.0.0.1", created_ts=1, expires_ts=121))
    run_migrations(db_url)
    cols = {c["name"]: c for c in inspect(eng).get_columns("login_requests")}
    assert cols["code_challenge"]["nullable"] and cols["key_thumbprint"]["nullable"]
    with eng.connect() as c:
        row = c.execute(select(s.login_requests)).one()
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    assert row.code_challenge is None and row.key_thumbprint is None
    assert [d for d in diffs if any(n in repr(d) for n in ("code_challenge", "key_thumbprint"))] == []
    eng.dispose()
