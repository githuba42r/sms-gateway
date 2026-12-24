"""Task 53 SQL: jobs as conversation entries, upload claims and the out-message/job candidate join. Runs on every
backend (set TEST_DATABASE_URL for PostgreSQL / MariaDB)."""
from smsgw.db.repos import Device, Job


def mk(repos, account, jid, blind, ts, device="dev1", text=b"t", matched=None):
    return repos.jobs.create(Job(id=jid, account_id=account.id, device_id=device, to_enc=b"e", to_blind=blind,
                                 text_enc=text, created_ts=ts, updated_ts=ts, matched_device_msg_id=matched))


def msg(repos, account, mid, blind, ts, direction="out", device="dev1"):
    repos.messages.insert_if_new(device, "d" + mid, account_id=account.id, direction=direction, address_enc=b"a",
                                 address_blind=blind, body_enc=b"b", ts_ms=ts, message_id=mid)


def test_job_list_page_keyset(repos, account, device):
    for jid, ts in (("a", 10), ("b", 10), ("c", 11)):
        mk(repos, account, jid, "B", ts)
    ids = lambda **kw: [j.id for j in repos.jobs.list_page(account.id, **kw)]
    assert ids() == ["a", "b", "c"]
    assert ids(after=(10_000, "a")) == ["b", "c"]
    assert ids(after=(10_000, "b")) == ["c"]
    assert ids(after=(10_500, "zzz")) == ["c"]          # ms between seconds: strictly later seconds only
    assert ids(after=(9_999, "zzz")) == ["a", "b", "c"]
    assert ids(address_blind="X") == []
    assert ids(limit=2) == ["a", "b"]


def test_job_list_conversations(repos, account, device):
    repos.devices.create(Device(id="dev2", account_id=account.id, name="B", created_ts=1))
    mk(repos, account, "a", "B1", 10)
    mk(repos, account, "b", "B1", 30)
    mk(repos, account, "c", "B2", 20, device="dev2")
    rows = repos.jobs.list_conversations(account.id)
    assert [(j.id, n) for j, n in rows] == [("b", 2), ("c", 1)]
    assert [(j.id, n) for j, n in repos.jobs.list_conversations(account.id, device_id="dev1")] == [("b", 2)]
    assert [(j.id, n) for j, n in repos.jobs.list_conversations(account.id, limit=1)] == [("b", 2)]
    assert [(j.id, n) for j, n in repos.jobs.list_conversations(account.id, blinds=["B2"])] == [("c", 1)]
    assert repos.jobs.list_conversations(account.id, blinds=[]) == []


def test_unmatched_near_and_claim(repos, account, device):
    mk(repos, account, "a", "B", 1000)
    mk(repos, account, "far", "B", 5000)
    mk(repos, account, "other", "X", 1000)
    near = lambda ts: [j.id for j in repos.jobs.unmatched_near(account.id, "dev1", "B", ts, 600_000)]
    assert near(1_000_000) == ["a"]
    assert near(1_600_000) == ["a"] and near(1_600_001) == []
    assert near(400_000) == ["a"] and near(399_999) == []
    assert repos.jobs.claim_upload("a", "m1") is True
    assert repos.jobs.claim_upload("a", "m2") is False
    assert near(1_000_000) == []
    assert repos.jobs.by_matched_upload("dev1", "m1").id == "a"
    assert repos.jobs.by_matched_upload("dev1", "m2") is None
    assert repos.jobs.by_matched_upload("dev2", "m1") is None


def test_out_job_candidates_join(repos, account, device):
    mk(repos, account, "j1", "B", 1000)
    mk(repos, account, "j2", "B", 1000, matched="x")        # already claimed: never a candidate
    msg(repos, account, "m1", "B", 1_000_000)
    msg(repos, account, "m2", "B", 1_700_000)               # outside the window
    msg(repos, account, "m3", "B", 1_000_000, direction="in")
    msg(repos, account, "m4", "C", 1_000_000)
    got = [(m.id, j.id) for m, j in repos.messages.out_job_candidates(account.id, window_ms=600_000)]
    assert got == [("m1", "j1")]
    assert repos.messages.out_job_candidates(account.id, window_ms=600_000, address_blind="C") == []
    assert repos.messages.out_job_candidates(account.id, window_ms=600_000, device_id="devX") == []


def test_message_list_conversations_blinds_and_unlimited(repos, account, device):
    msg(repos, account, "m1", "B1", 10)
    msg(repos, account, "m2", "B2", 20)
    assert [(m.id, n) for m, n in repos.messages.list_conversations(account.id, limit=None)] == [("m2", 1), ("m1", 1)]
    assert [(m.id, n) for m, n in repos.messages.list_conversations(account.id, limit=None, blinds=["B1"])] == [("m1", 1)]
    assert repos.messages.list_conversation(account.id, "B1", device_id="nope") == []
