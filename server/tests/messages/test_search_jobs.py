"""Task 39 (Task 53 follow-up): GET /api/v1/search also finds the gateway's own sent jobs, with the same 90-day window,
scan limit, result cap and newest-first order as message search; a phone SENT-box copy of a job is not shown twice."""
from smsgw.messages import InboundItem

from .conftest import auth

DAY_MS = 86_400_000


def _search(client, token, q):
    r = client.get("/api/v1/search?q=" + q, headers=auth(token))
    assert r.status_code == 200, r.get_data()
    return r.get_json()


def test_search_finds_a_sent_job_by_text_and_recipient(client, jobs, account, device, token, clock):
    (j,) = jobs.enqueue(account, "+61412000111", "Dinner at eight?")
    res = _search(client, token, "dinner")["results"]
    assert [(m["direction"], m["body"], m["job_id"], m["state"]) for m in res] == [
        ("out", "Dinner at eight?", j.id, "queued")]
    assert res[0]["address"] == "+61412000111"
    assert [m["job_id"] for m in _search(client, token, "000111")["results"]] == [j.id]


def test_search_merges_jobs_and_messages_newest_first(client, jobs, msgs, account, device, token, clock):
    now_ms = int(clock.t * 1000)
    msgs.ingest(device, [InboundItem("old", "in", "0412000222", "pizza tonight", 5, now_ms - 5000),
                         InboundItem("new", "in", "0412000222", "pizza again", 5, now_ms + 5000)])
    (j,) = jobs.enqueue(account, "+61412000222", "pizza ok")
    bodies = [m["body"] for m in _search(client, token, "pizza")["results"]]
    assert bodies == ["pizza again", "pizza ok", "pizza tonight"]


def test_search_does_not_show_a_matched_sent_box_copy_twice(client, jobs, msgs, account, device, token, clock):
    (j,) = jobs.enqueue(account, "+61412000333", "unique words here")
    msgs.ingest(device, [InboundItem("sentbox", "out", "+61412000333", "unique words here", 5, int(clock.t * 1000))])
    res = _search(client, token, "unique")["results"]
    assert len(res) == 1 and res[0]["job_id"] == j.id


def test_search_jobs_window_and_isolation(client, jobs, account, device, token, clock, repos, services):
    (j,) = jobs.enqueue(account, "+61412000444", "needle in a job")
    clock.t += 91 * 86400
    assert _search(client, token, "needle")["results"] == []          # outside the 90-day window
    other = repos.accounts.create("bob", status="active", now=1)
    t = services.tokens.issue_token(other.id, {"read"}, None, "b")
    clock.t -= 91 * 86400
    assert client.get("/api/v1/search?q=needle", headers=auth(t)).get_json()["results"] == []


def test_search_device_restricted_token_sees_only_its_device_jobs(client, jobs, account, device, services, repos):
    from smsgw.db.repos import Device
    repos.devices.create(Device(id="dev2", account_id=account.id, name="Other", status="active", created_ts=1))
    jobs.enqueue(account, "+61412000555", "shared word", device_id="dev2")
    jobs.enqueue(account, "+61412000556", "shared word", device_id=device.id)
    t = services.tokens.issue_token(account.id, {"read"}, device.id, "r")
    res = client.get("/api/v1/search?q=shared", headers=auth(t)).get_json()["results"]
    assert [m["device_id"] for m in res] == [device.id]
