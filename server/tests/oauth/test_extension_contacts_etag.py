"""Spec §8.3 relies on GET /api/v1/contacts revalidation through a key-bound extension token: ETag + If-None-Match -> 304
(the header is not part of the signing string), Cache-Control: no-store on both answers, and a changed book -> 200 + new ETag."""
from contacts.conftest import SAMPLE, c


def test_conditional_contacts_fetch_with_an_extension_token(w, ext):
    ext.register()
    assert w.upload(SAMPLE).status_code == 200
    r = ext.call("GET", "/api/v1/contacts")
    assert r.status_code == 200 and len(r.json["contacts"]) == 3
    etag = r.headers["ETag"]
    assert etag.startswith('"') and r.headers["Cache-Control"] == "no-store"
    r = ext.call("GET", "/api/v1/contacts", extra={"If-None-Match": etag})
    assert r.status_code == 304 and r.get_data() == b""
    assert r.headers["ETag"] == etag and r.headers["Cache-Control"] == "no-store"
    # the proof is still required and checked on a conditional request
    r = ext.call("GET", "/api/v1/contacts", proof=False, extra={"If-None-Match": etag})
    assert r.status_code == 401 and r.json == {"error": "key_proof_required"}
    # another query is another representation
    assert ext.call("GET", "/api/v1/contacts?limit=2", extra={"If-None-Match": etag}).status_code == 200
    # a new snapshot changes the ETag: the cached copy is stale
    w.clock.t += 60
    assert w.upload(SAMPLE + [c("4", "Dee Dee", "0400 111 222")], sync_id="sync-00000002").status_code == 200
    r = ext.call("GET", "/api/v1/contacts", extra={"If-None-Match": etag})
    assert r.status_code == 200 and r.headers["ETag"] != etag and len(r.json["contacts"]) == 4
