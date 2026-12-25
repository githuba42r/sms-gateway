"""Task 74b: number uniqueness at the repository level (migration 0019, the number lock, races), on SQLite and
(TEST_DATABASE_URL) PostgreSQL / MariaDB."""
import threading

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, inspect, insert, select

from smsgw.db import schema as s
from smsgw.db.engine import alembic_config, make_engine, run_migrations
from smsgw.db.repos import Device, NumberConflict, PairingSpent, PairingToken, Sim
from smsgw.db.sql_repos import build_repos

B1, B2 = "1" * 64, "2" * 64


def _dev(repos, acct, did, bidx=B1, hw=None, status="active", **kw):
    return repos.devices.create(Device(id=did, account_id=acct.id, name=did, status=status, hardware_id=hw, created_ts=1),
                                [Sim(did, 1, login_bidx=bidx)] if bidx else [], exclusive=True, **kw)


@pytest.fixture
def bob(repos):
    return repos.accounts.create("bob", status="active", now=1000)


def test_schema_matches_and_upgrade_from_0018_keeps_rows(db_url):
    cfg = alembic_config(db_url)
    command.upgrade(cfg, "0018")
    eng = make_engine(db_url)
    with eng.begin() as c:
        c.execute(insert(s.accounts).values(id="a" * 32, username="alice", role="user", status="active", created_ts=1))
        c.execute(s.devices.insert().values(id="d" * 32, account_id="a" * 32, name="p", status="active", created_ts=1))
    run_migrations(db_url)
    insp = inspect(eng)
    assert "number_notices" in insp.get_table_names()
    assert "number_alert_ts" in {c["name"] for c in insp.get_columns("devices")}
    with eng.connect() as c:
        assert c.execute(select(func.count()).select_from(s.devices)).scalar_one() == 1
        diffs = compare_metadata(MigrationContext.configure(c, opts={"compare_type": False}), s.metadata)
    assert [d for d in diffs if any(n in repr(d) for n in ("number_notices", "number_alert"))] == []
    eng.dispose()


def test_exclusive_create_refuses_other_accounts_numbers_and_phones(repos, account, bob):
    _dev(repos, account, "a1", hw="h" * 64)
    with pytest.raises(NumberConflict) as e:
        _dev(repos, bob, "b1")
    assert [(h.account_id, h.device_ids, h.via) for h in e.value.holders] == [(account.id, ("a1",), "sim")]
    assert repos.devices.get("b1") is None and repos.devices.list_sims("b1") == []
    with pytest.raises(NumberConflict) as e:                               # the same phone, another number
        _dev(repos, bob, "b2", bidx=B2, hw="h" * 64)
    assert e.value.holders[0].via == "hardware"
    _dev(repos, account, "a2")                                             # the same account may repeat its number
    repos.devices.update_status("a1", "revoked")
    repos.devices.update_status("a2", "revoked")
    _dev(repos, bob, "b3", hw="h" * 64)                                    # revoked devices hold nothing
    assert repos.accounts.ids_by_sim_bidx(B1) == [bob.id]


def test_mobile_field_and_sims_exclude_each_other(repos, account, bob):
    repos.accounts.set_mobile(account.id, b"e", B1)
    with pytest.raises(NumberConflict) as e:
        _dev(repos, bob, "b1")
    assert e.value.holders[0].via == "mobile" and e.value.holders[0].device_ids == ()
    _dev(repos, bob, "b2", bidx=B2)
    with pytest.raises(NumberConflict):
        repos.accounts.set_mobile(account.id, b"e", B2)
    assert repos.accounts.get(account.id).mobile_bidx == B1                # unchanged
    repos.accounts.set_mobile(bob.id, b"e", B2)                            # own SIM as own mobile


def test_consume_in_the_same_transaction(repos, account, bob):
    repos.pairing.create(PairingToken(id="p1", account_id=bob.id, token_hash="t" * 64, code="c" * 32, expires_ts=10 ** 10))
    _dev(repos, account, "a1")
    with pytest.raises(NumberConflict):
        _dev(repos, bob, "b1", pairing_id="p1", consume_at=100)
    assert repos.pairing.get("p1").used is False                           # a refusal leaves the code unspent
    _dev(repos, bob, "b1", bidx=B2, pairing_id="p1", consume_at=100)
    assert repos.pairing.get("p1").used is True and repos.pairing.get("p1").device_id == "b1"
    with pytest.raises(PairingSpent):
        _dev(repos, bob, "b2", bidx=None, pairing_id="p1", consume_at=100)
    assert repos.devices.get("b2") is None


def test_repair_checks_and_rolls_back(repos, account, bob):
    _dev(repos, account, "a1")
    _dev(repos, bob, "b1", bidx=B2)
    repos.pairing.create(PairingToken(id="p1", account_id=bob.id, token_hash="t" * 64, code="c" * 32, expires_ts=10 ** 10))
    with pytest.raises(NumberConflict):
        repos.devices.repair("b1", {"name": "x"}, [Sim("b1", 1, login_bidx=B1)], 5, pairing_id="p1", consume_at=5,
                             exclusive_for=bob.id)
    assert repos.devices.get("b1").name == "b1" and repos.pairing.get("p1").used is False
    repos.devices.update_status("b1", "blocked")
    assert repos.devices.repair("b1", {"name": "x"}, [], 5, pairing_id="p1", consume_at=5, exclusive_for=bob.id) is False
    assert repos.pairing.get("p1").used is False                           # blocked: nothing written, code unspent


def test_replace_sims_withholds_held_numbers(repos, account, bob):
    _dev(repos, account, "a1")
    _dev(repos, bob, "b1", bidx=None)
    out = repos.devices.replace_sims("b1", [Sim("b1", 1, number_enc=b"n", login_bidx=B1), Sim("b1", 2, number_enc=b"m",
                                                                                                login_bidx=B2)],
                                     account_id=bob.id)
    assert [(sid, [h.account_id for h in hs]) for sid, hs in out] == [(1, [account.id])]
    rows = {x.subscription_id: x for x in repos.devices.list_sims("b1")}
    assert (rows[1].number_enc, rows[1].login_bidx) == (None, None) and rows[2].login_bidx == B2
    assert repos.devices.replace_sims("a1", [Sim("a1", 1, login_bidx=B1)], account_id=account.id) == []


def test_notice_claim_window_and_alert_flag(repos, account, bob):
    n = repos.number_notices
    assert n.claim(account.id, bob.id, 1000, 100) is True
    assert n.claim(account.id, bob.id, 1050, 100) is False
    assert n.claim(bob.id, account.id, 1050, 100) is True                  # its own pair
    assert n.claim(account.id, bob.id, 1100, 100) is True
    _dev(repos, account, "a1")
    repos.devices.set_number_alert(["a1"], 77)
    assert repos.devices.get("a1").number_alert_ts == 77
    assert repos.devices.clear_number_alert("a1") is True and repos.devices.clear_number_alert("a1") is False
    repos.accounts.delete(bob.id)                                          # cascades
    with repos.devices.engine.connect() as c:
        assert c.execute(select(func.count()).select_from(s.number_notices)).scalar_one() == 0


@pytest.mark.parametrize("kind", ["devices", "mixed"])
def test_concurrent_writers_never_end_with_two_accounts(repos, kind):
    """Several accounts write the same number at once (device creates, or creates racing the mobile field), many rounds."""
    accts = [repos.accounts.create(f"u{i}", status="active", now=1) for i in range(4)]
    for rnd in range(5):
        bidx = f"{rnd:064d}"
        barrier = threading.Barrier(len(accts))
        wins, errors = [], []

        def go(i):
            try:
                barrier.wait()
                if kind == "mixed" and i % 2:
                    repos.accounts.set_mobile(accts[i].id, b"e", bidx)
                else:
                    _dev(repos, accts[i], f"d{rnd}{i}", bidx=bidx)
                wins.append(i)
            except NumberConflict:
                pass
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))
        ts = [threading.Thread(target=go, args=(i,)) for i in range(len(accts))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        assert errors == [] and len(wins) == 1, (rnd, wins, errors)
        holders = set(repos.accounts.ids_by_sim_bidx(bidx)) | set(repos.accounts.ids_by_mobile_bidx(bidx))
        assert holders == {accts[wins[0]].id}
