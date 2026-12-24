"""Owner reads: paging, ETag, search ranking, token scopes/isolation."""
import pytest

from .conftest import c, page


def many(n, start=0):
    return [c(f"id{i}", f"Person {i:03d}", f"04123{i:05d}") for i in range(start, start + n)]


def walk(w, limit, **q):
    seen, cur = [], None
    while True:
        params = dict(q, limit=limit, **({"cursor": cur} if cur else {}))
        j = w.get("/api/v1/contacts", query_string=params).json
        seen += [x["id"] for x in j["contacts"]]
        cur = j["next_cursor"]
        if not cur:
            return seen


def test_pagination_covers_everything_once(w):
    w.upload(many(120))
    seen = walk(w, 25)
    assert len(seen) == 120 and len(set(seen)) == 120
    r = w.get("/api/v1/contacts?limit=5000")      # clamped to 1000
    assert r.status_code == 200 and len(r.json["contacts"]) == 120 and r.json["next_cursor"] is None


def test_cursor_is_stable_while_rows_are_updated_and_deleted(w):
    w.upload(many(60), sync_id="sync-AAAAAAAA")
    first = w.get("/api/v1/contacts?limit=20").json
    cur = first["next_cursor"]
    # a re-sync of the same people (ids unchanged) lands between page fetches, minus the last 10
    w.upload(many(50), sync_id="sync-BBBBBBBB")
    ids, nm = [x["id"] for x in first["contacts"]], [x["name"] for x in first["contacts"]]
    while cur:
        j = w.get("/api/v1/contacts", query_string={"limit": 20, "cursor": cur}).json
        ids += [x["id"] for x in j["contacts"]]
        nm += [x["name"] for x in j["contacts"]]
        cur = j["next_cursor"]
    assert len(ids) == len(set(ids))                      # no duplicates
    assert {f"Person {i:03d}" for i in range(50)} <= set(nm)       # nothing that still exists was skipped


def test_bad_cursor_and_limit(w):
    assert w.get("/api/v1/contacts?cursor=%21%21").status_code == 400
    assert w.get("/api/v1/contacts?limit=x").status_code == 400


def test_responses_are_no_store_and_etag_304(w):
    w.upload(many(3))
    r = w.get("/api/v1/contacts")
    assert r.headers["Cache-Control"] == "no-store" and r.headers["ETag"]
    r2 = w.get("/api/v1/contacts", headers={"If-None-Match": r.headers["ETag"]})
    assert r2.status_code == 304 and r2.headers["Cache-Control"] == "no-store" and r2.get_data() == b""
    w.clock.t += 5
    w.upload(many(4), sync_id="sync-BBBBBBBB")
    r3 = w.get("/api/v1/contacts", headers={"If-None-Match": r.headers["ETag"]})
    assert r3.status_code == 200 and r3.headers["ETag"] != r.headers["ETag"]
    # a different query is a different representation
    assert w.get("/api/v1/contacts?limit=1").headers["ETag"] != r3.headers["ETag"]
    assert w.get("/api/v1/contacts?include_invalid=1").headers["ETag"] != r3.headers["ETag"]


def test_etag_changes_when_forgotten(w):
    w.upload(many(3))
    e = w.get("/api/v1/contacts").headers["ETag"]
    assert w.client.delete("/api/v1/contacts", headers=w.csrf, json={"confirm": "forget"}).status_code == 200
    r = w.get("/api/v1/contacts", headers={"If-None-Match": e})
    assert r.status_code == 200 and r.json["contacts"] == [] and r.json["synced"] == {}


def test_device_filter_and_ownership(w):
    d2 = w.more_device()
    w.upload([c("1", "OnPixel", "0412345671")])
    w.upload([c("1", "OnTablet", "0412345672")], dev=d2)
    j = w.get(f"/api/v1/contacts?device_id={d2.device_id}").json
    assert [x["name"] for x in j["contacts"]] == ["OnTablet"] and list(j["synced"]) == [d2.device_id]
    assert w.get("/api/v1/contacts?device_id=nope").status_code == 404
    cl, csrf, bdev = w.other_user()
    assert cl.get(f"/api/v1/contacts?device_id={w.dev.device_id}").status_code == 404
    assert cl.get("/api/v1/contacts").json["contacts"] == []         # never someone else's contacts


SEARCH = [c("1", "Anna Nguyen", "0412345671"), c("2", "Joanna Smith", "0412345672"),
          c("3", "Bob Annabel", "0412345673"), c("4", "Émile Zola", "0412345674"),
          c("5", "Zoë Müller", "+61 2 9374 4000"), c("6", "Carol", "+14155552671"), c("7", "No Valid", "123")]


def q(w, text, **kw):
    r = w.get("/api/v1/contacts", query_string=dict(q=text, **kw))
    assert r.status_code == 200, r.json
    return [x["name"] for x in r.json["contacts"]]


def test_search_ranking_prefix_then_substring_then_digits(w):
    w.upload(SEARCH)
    assert q(w, "ann") == ["Anna Nguyen", "Bob Annabel", "Joanna Smith"]    # word-prefix first, substring after
    assert q(w, "anna ng") == ["Anna Nguyen"]
    assert q(w, "9374") == ["Zoë Müller"]                                    # digits inside a number
    assert q(w, "04123456") == ["Anna Nguyen", "Bob Annabel", "Émile Zola", "Joanna Smith"]
    assert sorted(q(w, "0412345672")) == ["Joanna Smith"]
    assert q(w, "(415) 555") == ["Carol"]


def test_search_is_accent_and_case_insensitive(w):
    w.upload(SEARCH)
    assert q(w, "EMILE") == ["Émile Zola"] and q(w, "émile") == ["Émile Zola"]
    assert q(w, "zoe muller") == ["Zoë Müller"] and q(w, "ZOË") == ["Zoë Müller"]


def test_search_national_form_matches_e164_digits(w):
    w.upload(SEARCH)
    assert q(w, "0293744000") == ["Zoë Müller"]       # leading trunk 0 dropped when matching E.164 digits


def test_search_hides_invalid_unless_asked_and_caps_at_50(w):
    w.upload(SEARCH + many(80))
    assert q(w, "no valid") == []
    assert q(w, "no valid", include_invalid=1) == ["No Valid"]
    assert len(q(w, "person")) == 50
    assert w.get("/api/v1/contacts?q=").status_code == 400
    assert w.get("/api/v1/contacts?q=" + "a" * 101).status_code == 400


def test_search_is_scoped_to_the_account(w):
    w.upload(SEARCH)
    cl, csrf, bdev = w.other_user()
    assert cl.get("/api/v1/contacts?q=anna").json["contacts"] == []


# ---- tokens ----
def test_token_scopes_and_device_restriction(w):
    d2 = w.more_device()
    w.upload([c("1", "OnPixel", "0412345671")])
    w.upload([c("1", "OnTablet", "0412345672")], dev=d2)
    cl = w.app.test_client()
    read_all = w.token(["read"])
    assert [x["name"] for x in cl.get("/api/v1/contacts", headers=read_all).json["contacts"]].__len__() == 2
    only_send = w.token(["send"])
    assert cl.get("/api/v1/contacts", headers=only_send).status_code == 403
    pix = w.token(["read", "send"], device_id=w.dev.device_id)
    j = cl.get("/api/v1/contacts", headers=pix).json
    assert [x["name"] for x in j["contacts"]] == ["OnPixel"] and list(j["synced"]) == [w.dev.device_id]
    assert cl.get(f"/api/v1/contacts?device_id={d2.device_id}", headers=pix).status_code == 403
    assert [x["name"] for x in cl.get("/api/v1/contacts?q=on", headers=pix).json["contacts"]] == ["OnPixel"]
    # restricted token cannot ring or forget another device either
    assert cl.post(f"/api/v1/devices/{d2.device_id}/contacts/sync", headers=pix).status_code == 404
    assert cl.delete(f"/api/v1/devices/{d2.device_id}/contacts", headers=pix, json={"confirm": "forget"}).status_code == 401


def test_anonymous_gets_401(w):
    assert w.app.test_client().get("/api/v1/contacts").status_code == 401
