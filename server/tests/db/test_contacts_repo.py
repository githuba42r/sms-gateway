"""Task 41 repos: contacts + contact_syncs (migration 0007), snapshot swap, cascades. Runs on SQLite/PG/MariaDB."""
from smsgw.db.repos import Contact


def row(i, sync="s1", dev="dev1", acct=None):
    return Contact(id=f"{i:032x}", account_id=acct, device_id=dev, source_id=f"src{i}", sync_id=sync,
                   name_enc=b"n", numbers_enc=b"u", number_blinds="[]", updated_ts=1)


def test_apply_page_swap_and_cascade(repos, account, device):
    r = repos.contacts
    rows = [row(i, acct=account.id) for i in range(3)]
    assert r.apply_page(device.id, account.id, "s1", 0, rows, True, 100, 10) == ("ok", 3, 0)
    assert [s.count for s in r.sync_states(account.id)] == [3]
    second = [Contact(**{**rows[0].__dict__, "sync_id": "s2"})]
    assert r.apply_page(device.id, account.id, "s2", 0, second, False, 200, 10) == ("ok", 1, 0)
    assert r.count_for_device(device.id) == 3                       # nothing deleted before final
    assert r.apply_page(device.id, account.id, "s2", 1, [], True, 300, 10) == ("ok", 1, 2)
    assert r.count_for_device(device.id) == 1
    st = r.sync_states(account.id)[0]
    assert (st.sync_id, st.last_complete_ts, st.count) == ("s2", 300, 1)
    assert r.apply_page(device.id, account.id, "s3", 5, [], True, 400, 10)[0] == "superseded"
    assert r.apply_page(device.id, account.id, "s4", 0, [row(i, "s4", acct=account.id) for i in range(11)],
                        False, 400, 10)[0] == "too_many"
    assert r.count_for_device(device.id) == 1                       # rolled back
    repos.devices.delete(device.id)
    assert r.sync_states(account.id) == [] and r.list_page(account.id) == []


def test_account_delete_cascades_and_delete_helpers(repos, account, device):
    r = repos.contacts
    r.apply_page(device.id, account.id, "s1", 0, [row(1, acct=account.id), row(2, acct=account.id)], True, 1, 10)
    assert r.delete_for_account(account.id) == (1, 2)
    assert r.sync_states(account.id) == []
    r.apply_page(device.id, account.id, "s1", 0, [row(1, acct=account.id)], True, 1, 10)
    repos.accounts.delete(account.id)
    from sqlalchemy import select, func
    from smsgw.db import schema as s
    with repos.contacts.engine.connect() as c:
        assert c.execute(select(func.count()).select_from(s.contacts)).scalar_one() == 0
        assert c.execute(select(func.count()).select_from(s.contact_syncs)).scalar_one() == 0
