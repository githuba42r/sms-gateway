"""Roadmap E1: an extension token (key-bound) may stage a picture (POST /api/v1/attachments, raw body, the proof covers the
SHA-256 of the raw bytes) and send it (POST /api/v1/messages with ``attachments``). Every MMS rule of a session or API token
still applies (MMS on, the phone's ``mms_send``, the size and count limits, the ids are the account's own staged uploads),
and the extension stays text + attachments only: no ``subject``, no ``?thumb_of=`` thumbnails, no other attachment route."""
from urllib.parse import quote

import pytest

from mms.conftest import GIF, HEIC, JPEG, PEER, PNG, MmsWorld
from oauth.conftest import Ext

DENIED = {"error": "extension_token_route_not_allowed"}
UPLOAD = "/api/v1/attachments"


def upload(ext, data, ctype="image/jpeg", name="photo.jpg", proof=True, signed=None, query="", headers=None):
    """A raw-body upload exactly as the extension sends it; ``signed`` signs other bytes than the ones sent."""
    path = UPLOAD + query
    h = {"Authorization": "Bearer " + ext.token, "Content-Type": ctype}
    if name:
        h["X-Filename"] = quote(name)
    if proof:
        h.update(ext.sign("POST", path, data if signed is None else signed))
    h.update(headers or {})
    return ext.w.app.test_client().post(path, data=data, headers=h)


def staged(ext, data=JPEG, ctype="image/jpeg"):
    r = upload(ext, data, ctype)
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.json["id"]


def send(ext, ids, text="look", **kw):
    return ext.call("POST", "/api/v1/messages", {"to": PEER, "text": text, "attachments": ids, **kw})


def world(tmp_path, **settings):
    return MmsWorld(tmp_path, settings=settings) if settings else MmsWorld(tmp_path)


@pytest.fixture
def mx(tmp_path):
    """An MMS world (alice's phone advertises mms_send, a 600 000 byte carrier limit) and a signed-in extension."""
    w = world(tmp_path)
    e = Ext(w)
    e.register()
    return w, e


def test_upload_then_send_an_mms(mx):
    w, e = mx
    ids = [staged(e, JPEG), staged(e, PNG, "image/png"), staged(e, GIF, "image/gif")]
    r = send(e, ids)
    assert r.status_code == 202, r.json
    job = w.ns.repos.jobs.get(r.json["jobs"][0]["id"])
    assert job.kind == "mms"
    assert [a.id for a in w.ns.repos.attachments.for_job(job.id)] == ids       # the staged uploads, in order
    r = send(e, [staged(e)], text="")                                            # text may be empty with a picture
    assert r.status_code == 202, r.json


def test_upload_answer_shape(mx):
    _, e = mx
    r = upload(e, JPEG)
    assert r.status_code == 201
    assert set(r.json) == {"id", "content_type", "size", "expires_ts"} and r.json["size"] == len(JPEG)


def test_upload_above_the_app_wide_1_mib_cap_but_within_the_mms_cap(mx):
    _, e = mx
    big = JPEG + b"\x00" * (1536 * 1024)                       # 1.5 MiB: the proof reads the body under the MMS cap, not 1 MiB
    r = upload(e, big)
    assert r.status_code == 201, r.get_data(as_text=True)
    assert r.json["size"] == len(big)


def test_upload_needs_a_valid_proof_over_the_raw_bytes(mx):
    _, e = mx
    r = upload(e, JPEG, proof=False)
    assert r.status_code == 401 and r.json == {"error": "key_proof_required"}
    r = upload(e, JPEG, signed=PNG)                              # signed other bytes
    assert r.status_code == 401 and r.json == {"error": "key_proof_invalid"}
    r = upload(e, JPEG, signed=b"")
    assert r.status_code == 401 and r.json == {"error": "key_proof_invalid"}
    other = Ext(e.w)                                             # another browser's key with this token
    h = other.sign("POST", UPLOAD, JPEG)
    r = upload(e, JPEG, proof=False, headers=h)
    assert r.status_code == 401 and r.json == {"error": "key_proof_invalid"}


def test_send_with_attachments_needs_a_valid_proof(mx):
    _, e = mx
    aid = staged(e)
    r = e.call("POST", "/api/v1/messages", {"to": PEER, "text": "x", "attachments": [aid]}, proof=False)
    assert r.status_code == 401 and r.json == {"error": "key_proof_required"}


def test_over_the_upload_cap(tmp_path):
    w = world(tmp_path, mms_max_attachment_bytes=4096)
    e = Ext(w)
    e.register()
    r = upload(e, JPEG + b"\x00" * 4096)
    assert r.status_code == 413 and r.json["error"] == "payload_too_large"
    assert upload(e, JPEG).status_code == 201                    # 2061 bytes: fine


def test_over_the_carrier_limit_and_too_many(tmp_path):
    w = world(tmp_path, mms_max_attachments=2)
    e = Ext(w)
    e.register()
    w.enable(w.dev, limit=4000)
    a, b = staged(e), staged(e)
    r = send(e, [a, b])                                          # 2 x 2061 + text + 2 KiB overhead > 4000
    assert r.status_code == 422 and r.json == {"error": "mms_too_large", "detail": "4000"}
    r = send(e, [a, b, staged(e)])
    assert r.status_code == 422 and r.json["error"] == "too_many_attachments"


def test_unsupported_and_mismatched_types(mx):
    _, e = mx
    assert upload(e, HEIC, "image/heic").json["error"] == "unsupported_type"
    r = upload(e, PNG, "image/jpeg")
    assert r.status_code == 422 and r.json["error"] == "type_mismatch"


def test_foreign_attachment_id(mx):
    w, e = mx
    bob, bcsrf, _ = w.other_user("bob")
    h = dict(bcsrf, **{"Content-Type": "image/jpeg"})
    r = bob.post(UPLOAD, data=JPEG, headers=h)
    assert r.status_code == 201, r.json
    r = send(e, [r.json["id"]])
    assert r.status_code == 422 and r.json["error"] == "unknown_attachment"
    r = send(e, [staged(e), "f" * 32])
    assert r.status_code == 422 and r.json["error"] == "unknown_attachment"


def test_mms_send_off_on_the_phone(mx):
    w, e = mx
    aid = staged(e)
    w.enable(w.dev, send=False)
    r = send(e, [aid])
    assert r.status_code == 409 and r.json["error"] == "device_lacks_mms"


def test_mms_disabled_on_the_server(tmp_path):
    w = world(tmp_path, mms_enabled=False)
    e = Ext(w)
    e.register()
    r = upload(e, JPEG)
    assert r.status_code == 403 and r.json["error"] == "mms_disabled"
    r = send(e, ["a" * 32])
    assert r.status_code == 403 and r.json["error"] == "mms_disabled"
    assert e.call("POST", "/api/v1/messages", {"to": PEER, "text": "plain text still works"}).status_code == 202


def test_still_text_and_attachments_only(mx):
    w, e = mx
    aid = staged(e)
    assert send(e, [aid], subject="Hi").json == DENIED                   # no subject
    assert upload(e, JPEG, query="?thumb_of=" + aid).json == DENIED      # no browser-made thumbnails
    for method, path in (("DELETE", UPLOAD + "/" + aid), ("GET", UPLOAD + "/" + aid), ("GET", UPLOAD + "/" + aid + "?thumb=1"),
                         ("GET", "/api/v1/device/jobs/" + "f" * 32 + "/attachments/" + aid)):
        r = e.call(method, path)
        assert r.status_code == 403 and r.json == DENIED, (method, path)
    r = send(e, [aid])                                                   # the refused requests left the upload alone
    assert r.status_code == 202, r.json


def test_web_session_and_api_token_uploads_are_unchanged(mx):
    w, _ = mx
    assert w.upload(JPEG).status_code == 201                             # session + CSRF
    tok = w.token(["send"])
    r = w.app.test_client().post(UPLOAD, data=JPEG, headers=dict(tok, **{"Content-Type": "image/jpeg"}))
    assert r.status_code == 201
    big = JPEG + b"\x00" * (2 * 1024 * 1024)
    r = w.app.test_client().post(UPLOAD, data=big, headers=dict(tok, **{"Content-Type": "image/jpeg"}))
    assert r.status_code == 413 and r.json["error"] == "payload_too_large"
