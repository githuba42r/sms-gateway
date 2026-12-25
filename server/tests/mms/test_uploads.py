"""MMS S2: POST/DELETE/GET /api/v1/attachments: sniffing, caps, quota, serving headers, Range, scopes, CSRF, IDOR."""
import json

import pytest

from mms.conftest import GIF, HEIC, JPEG, MP4, PEER, PNG, SVG, VCARD, mms_item, sha

EXACT = {"Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; media-src 'self'",
         "X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin",
         "Cache-Control": "private, no-store", "Accept-Ranges": "bytes"}


def test_upload_returns_metadata_and_stores_only_ciphertext(mw):
    r = mw.upload(JPEG, "image/jpeg", "Zoë photo.jpg")
    assert r.status_code == 201
    assert set(r.json) == {"id", "content_type", "size", "expires_ts"}
    assert r.json["content_type"] == "image/jpeg" and r.json["size"] == len(JPEG)
    assert r.json["expires_ts"] == int(mw.clock.t) + 86400
    a = mw.ns.repos.attachments.get(r.json["id"])
    assert a.state == "staged" and a.job_id is None and a.message_id is None
    ct = mw.ns.repos.blobs.get(a.blob_id)
    assert JPEG not in ct and JPEG[:64] not in ct and ct[:2] == b"v1"
    assert b"photo" not in a.name_enc and sha(JPEG).encode() not in a.digest_enc     # name and digest encrypted
    with mw.ns.engine.connect() as c:                                                  # nothing plaintext in the DB
        from sqlalchemy import text
        for table in ("attachments", "attachment_blobs"):
            for row in c.execute(text(f"SELECT * FROM {table}")):
                for v in row:
                    if isinstance(v, (bytes, str)):
                        b = v if isinstance(v, bytes) else v.encode()
                        assert b"photo" not in b and sha(JPEG).encode() not in b and JPEG[16:80] not in b


@pytest.mark.parametrize("data,ctype,want", [
    (JPEG, "image/jpeg", "image/jpeg"), (JPEG, "image/jpg", "image/jpeg"), (PNG, "image/png", "image/png"),
    (GIF, "image/gif", "image/gif"), (MP4, "video/mp4", "video/mp4"), (MP4, "audio/mp4", "audio/mp4"),
    (VCARD, "text/x-vcard", "text/vcard"), (VCARD, "text/vcard; charset=utf-8", "text/vcard"),
    (b"plain words", "text/plain", "text/plain"), (b"#!AMR\n" + b"\x00" * 30, "audio/amr", "audio/amr"),
])
def test_allowed_types_are_accepted_and_normalised(mw, data, ctype, want):
    r = mw.upload(data, ctype, None)
    assert r.status_code == 201, r.json
    assert r.json["content_type"] == want


@pytest.mark.parametrize("data,ctype,code", [
    (HEIC, "image/heic", "unsupported_type"), (HEIC, "image/jpeg", "unsupported_type"),
    (SVG, "image/svg+xml", "unsupported_type"), (b"<html></html>", "text/html", "unsupported_type"),
    (b"%PDF-1.7", "application/pdf", "unsupported_type"), (JPEG, "application/octet-stream", "unsupported_type"),
    (PNG, "image/jpeg", "type_mismatch"), (SVG, "image/png", "type_mismatch"), (b"\x00\x01binary", "text/plain", "type_mismatch"),
    (JPEG, "video/mp4", "type_mismatch"), (b"", "image/jpeg", "empty"),
])
def test_refused_types_and_mismatches(mw, data, ctype, code):
    r = mw.upload(data, ctype)
    assert r.status_code == 422 and r.json["error"] == code, r.json
    assert mw.ns.repos.blobs.count() == 0


def test_heic_refusal_says_convert(mw):
    assert "convert" in mw.upload(HEIC, "image/heic").json["detail"].lower()


def test_body_cap_refused_from_content_length_before_reading(small):
    w = small
    r = w.upload(b"\xff\xd8\xff" + b"x" * 5000)
    assert r.status_code == 413 and r.json["error"] == "payload_too_large"
    assert w.ns.repos.blobs.count() == 0


def test_body_cap_enforced_while_streaming_without_content_length(small):
    w = small

    import io
    h = dict(w.csrf, **{"Content-Type": "image/jpeg", "Transfer-Encoding": "chunked"})
    r = w.client.post("/api/v1/attachments", input_stream=io.BytesIO(b"\xff\xd8\xff" + b"x" * 10000), headers=h,
                      environ_overrides={"wsgi.input_terminated": True})        # chunked: no Content-Length
    assert r.status_code == 413 and r.json["error"] == "payload_too_large"
    assert w.ns.repos.blobs.count() == 0


def test_default_cap_is_2_mib_not_the_app_wide_1_mib(mw):
    big = b"\xff\xd8\xff" + b"\x00" * (1536 * 1024)
    assert mw.upload(big).status_code == 201
    assert mw.upload(b"\xff\xd8\xff" + b"\x00" * (2 * 1024 * 1024)).status_code == 413
    # every other route keeps the 1 MiB cap
    r = mw.client.post("/api/v1/messages", data=b"{" + b" " * (1024 * 1024 + 10) + b"}",
                       headers=dict(mw.csrf, **{"Content-Type": "application/json"}))
    assert r.status_code == 413


def test_quota_counts_ciphertext_and_refuses_with_422(small):
    w = small
    assert w.upload().status_code == 201 and w.upload().status_code == 201
    r = w.upload()
    assert r.status_code == 422 and r.json["error"] == "quota_exceeded"
    assert w.ns.repos.blobs.count() == 2


def test_csrf_required_for_session_upload_and_delete(mw):
    r = mw.client.post("/api/v1/attachments", data=JPEG, headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 403 and "CSRF" in r.get_data(as_text=True)
    aid = mw.staged()
    assert mw.client.delete(f"/api/v1/attachments/{aid}").status_code == 403
    assert mw.ns.repos.attachments.get(aid) is not None


def test_token_scopes(mw):
    read = mw.token(["read"])
    send = mw.token(["send"])
    assert mw.upload(headers=read, client=mw.app.test_client()).status_code == 403
    r = mw.upload(headers=send, client=mw.app.test_client())
    assert r.status_code == 201
    aid = r.json["id"]
    assert mw.app.test_client().get(f"/api/v1/attachments/{aid}", headers=send).status_code == 403
    assert mw.app.test_client().get(f"/api/v1/attachments/{aid}", headers=read).status_code == 200
    assert mw.app.test_client().delete(f"/api/v1/attachments/{aid}", headers=read).status_code == 403
    assert mw.app.test_client().delete(f"/api/v1/attachments/{aid}", headers=send).status_code == 200


def test_anonymous_and_admin_are_refused(mw):
    anon = mw.app.test_client()
    assert anon.post("/api/v1/attachments", data=JPEG, headers={"Content-Type": "image/jpeg"}).status_code == 401
    r = mw.upload(client=mw.admin, headers=mw.acsrf)
    assert r.status_code == 403 and r.json["error"] == "admin_cannot_use_user_features"
    aid = mw.staged()
    for cl, h in ((anon, {}), (mw.admin, mw.acsrf)):
        r = cl.get(f"/api/v1/attachments/{aid}", headers=h)
        assert r.status_code in (401, 403) and JPEG[20:60] not in r.get_data()


def test_delete_staged_removes_row_thumb_and_blob(mw):
    aid = mw.staged()
    r = mw.upload(JPEG, "image/jpeg", None, thumb_of=aid)
    assert r.status_code == 201
    assert mw.ns.repos.blobs.count() == 2
    assert mw.client.delete(f"/api/v1/attachments/{aid}", headers=mw.csrf).json == {"ok": True}
    assert mw.ns.repos.attachments.get(aid) is None and mw.ns.repos.attachments.get(r.json["id"]) is None
    assert mw.ns.repos.blobs.count() == 0
    assert mw.client.delete(f"/api/v1/attachments/{aid}", headers=mw.csrf).status_code == 404


def test_delete_after_send_is_409_in_use(mw):
    aid = mw.staged()
    assert mw.send([aid]).status_code == 202
    r = mw.client.delete(f"/api/v1/attachments/{aid}", headers=mw.csrf)
    assert r.status_code == 409 and r.json["error"] == "in_use"


def test_thumbnail_rules(mw):
    aid = mw.staged()
    assert mw.upload(PNG, "image/png", None, thumb_of=aid).json["error"] == "unsupported_type"
    big = b"\xff\xd8\xff" + b"\x00" * (65 * 1024)
    assert mw.upload(big, "image/jpeg", None, thumb_of=aid).status_code == 413
    assert mw.upload(JPEG, "image/jpeg", None, thumb_of="nope").json["error"] == "unknown_attachment"
    _, bob_csrf, _ = mw.other_user("bob")
    t = mw.upload(JPEG, "image/jpeg", None, thumb_of=aid)
    assert t.status_code == 201
    r = mw.client.get(f"/api/v1/attachments/{aid}?thumb=1", headers=mw.csrf)
    assert r.status_code == 200 and r.data == JPEG
    other = mw.staged(PNG, "image/png")
    assert mw.client.get(f"/api/v1/attachments/{other}?thumb=1", headers=mw.csrf).status_code == 404


def test_served_headers_are_exact_and_survive_the_global_hook(mw):
    aid = mw.staged(JPEG, "image/jpeg", "Zoë's photo.jpg")
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=mw.csrf)
    assert r.status_code == 200 and r.data == JPEG
    for k, v in EXACT.items():
        assert r.headers[k] == v, k
    assert r.headers["Content-Type"] == "image/jpeg"
    cd = r.headers["Content-Disposition"]
    assert cd.startswith("inline; ") and "filename*=UTF-8''Zo%C3%AB%27s%20photo.jpg" in cd
    assert r.headers.getlist("Content-Security-Policy") == [EXACT["Content-Security-Policy"]]


@pytest.mark.parametrize("data,ctype,disp", [(VCARD, "text/vcard", "attachment"), (b"words", "text/plain", "attachment"),
                                             (MP4, "video/mp4", "inline"), (GIF, "image/gif", "inline")])
def test_disposition_inline_only_for_media(mw, data, ctype, disp):
    aid = mw.staged(data, ctype, "x")
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=mw.csrf)
    assert r.headers["Content-Disposition"].split(";")[0] == disp
    assert r.headers["Content-Type"] == ctype and r.headers["X-Content-Type-Options"] == "nosniff"


def test_filenames_are_sanitised_when_served(mw):
    aid = mw.staged(JPEG, "image/jpeg", "../../etc/pa‮sswd\x07.jpg")
    cd = mw.client.get(f"/api/v1/attachments/{aid}", headers=mw.csrf).headers["Content-Disposition"]
    assert "/" not in cd.split("filename*=")[1] and "\x07" not in cd and "‮" not in cd
    assert "%E2%9F%A6U%2B202E%E2%9F%A7" in cd            # the shared sanitiser makes the RLO visible
    aid = mw.staged(JPEG, "image/jpeg", "x" * 300)
    cd = mw.client.get(f"/api/v1/attachments/{aid}", headers=mw.csrf).headers["Content-Disposition"]
    assert len(cd.split("filename*=UTF-8''")[1]) == 100
    aid = mw.staged(JPEG, "image/jpeg", None)
    assert 'filename="attachment.jpg"' in mw.client.get(f"/api/v1/attachments/{aid}", headers=mw.csrf).headers["Content-Disposition"]


def test_range_requests(mw):
    aid = mw.staged(MP4, "video/mp4", "v.mp4")
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=dict(mw.csrf, Range="bytes=10-19"))
    assert r.status_code == 206 and r.data == MP4[10:20]
    assert r.headers["Content-Range"] == f"bytes 10-19/{len(MP4)}"
    assert r.headers["Content-Security-Policy"] == EXACT["Content-Security-Policy"]
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=dict(mw.csrf, Range="bytes=-5"))
    assert r.status_code == 206 and r.data == MP4[-5:]
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=dict(mw.csrf, Range="bytes=500-"))
    assert r.status_code == 206 and r.data == MP4[500:]
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=dict(mw.csrf, Range=f"bytes={len(MP4)}-"))
    assert r.status_code == 416 and r.headers["Content-Range"] == f"bytes */{len(MP4)}"
    r = mw.client.get(f"/api/v1/attachments/{aid}", headers=dict(mw.csrf, Range="bytes=1-2,5-6"))
    assert r.status_code == 416


def test_other_account_and_device_bound_token_get_404(mw):
    aid = mw.staged()
    bob_cl, bob_csrf, bob_dev = mw.other_user("bob")
    r = bob_cl.get(f"/api/v1/attachments/{aid}", headers=bob_csrf)
    assert r.status_code == 404 and JPEG[20:60] not in r.data
    assert bob_cl.delete(f"/api/v1/attachments/{aid}", headers=bob_csrf).status_code == 404
    assert mw.ns.repos.attachments.get(aid) is not None
    # a token bound to alice's phone does not see a staged (device-less) upload nor another phone's attachments
    bound = mw.token(["read", "send"], device_id=mw.dev.device_id)
    assert mw.app.test_client().get(f"/api/v1/attachments/{aid}", headers=bound).status_code == 404
    assert mw.send([aid]).status_code == 202
    assert mw.app.test_client().get(f"/api/v1/attachments/{aid}", headers=bound).status_code == 200
    tab = mw.more_device("Tablet")
    mw.enable(tab)
    bound2 = mw.token(["read"], device_id=tab.device_id)
    assert mw.app.test_client().get(f"/api/v1/attachments/{aid}", headers=bound2).status_code == 404


def test_upload_rate_limit(mw):
    codes = [mw.upload(b"plain", "text/plain", None).status_code for _ in range(31)]
    assert codes[:30] == [201] * 30 and codes[30] == 429


def test_mms_disabled_server_wide(tmp_path):
    from mms.conftest import MmsWorld
    w = MmsWorld(tmp_path, settings={"mms_enabled": False})
    r = w.upload()
    assert r.status_code == 403 and r.json["error"] == "mms_disabled"
    r = w.send(["x" * 32])
    assert r.status_code == 403 and r.json["error"] == "mms_disabled"
    # received MMS: text kept, parts never requested (shown as not available)
    r = w.inbound([mms_item()])
    assert r.status_code == 200 and r.json["parts_needed"] == {"m1": []}
    m = w.client.get(f"/api/v1/messages?conversation={PEER.replace('+', '%2B')}", headers=w.csrf).json["messages"][0]
    assert m["kind"] == "mms" and m["attachments"][0]["state"] == "missing"


def test_upload_never_logs_names_or_digests(mw, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    aid = mw.staged(JPEG, "image/jpeg", "SecretName.jpg")
    mw.send([aid])
    text = caplog.text
    assert "SecretName" not in text and sha(JPEG) not in text
