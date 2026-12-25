"""Using a key-bound extension token (spec §3.4, §6.1, §6.4): proofs, replay, skew, encoded paths, Origin, no keyless extension tokens,
the token views, and that an extension token is never a session."""
import json

import pytest

from smsgw.db.repos import ApiToken
from smsgw.tokens import hash_token

from .conftest import Ext


@pytest.fixture
def reg(w, ext):
    ext.register()
    return ext


def test_good_proof(reg):
    r = reg.call("GET", "/api/v1/devices")
    assert r.status_code == 200 and r.json["devices"]


def test_no_proof(reg):
    r = reg.call("GET", "/api/v1/devices", proof=False)
    assert r.status_code == 401 and r.json == {"error": "key_proof_required"}
    r = reg.call("GET", "/api/v1/devices", proof=False, extra={"X-Key-Timestamp": str(int(reg.w.clock.t))})
    assert r.json == {"error": "key_proof_required"}


def test_wrong_key_bad_signature_and_malformed(w, reg):
    other = Ext(w)
    h = other.sign("GET", "/api/v1/devices")
    assert reg.call("GET", "/api/v1/devices", proof=False, extra=h).json == {"error": "key_proof_invalid"}
    h = reg.sign("GET", "/api/v1/conversations")                            # signed for another path
    assert reg.call("GET", "/api/v1/devices", proof=False, extra=h).json == {"error": "key_proof_invalid"}
    for bad in ({"X-Key-Timestamp": "abc", "X-Key-Signature": "x" * 86},
                {"X-Key-Timestamp": str(int(w.clock.t)), "X-Key-Signature": "!" * 86},
                {"X-Key-Timestamp": str(int(w.clock.t)), "X-Key-Signature": "A" * 86}):
        r = reg.call("GET", "/api/v1/devices", proof=False, extra=bad)
        assert r.status_code == 401 and r.json == {"error": "key_proof_invalid"}, bad


def test_replay_is_refused(reg):
    h = reg.sign("GET", "/api/v1/devices")
    assert reg.call("GET", "/api/v1/devices", proof=False, extra=h).status_code == 200
    r = reg.call("GET", "/api/v1/devices", proof=False, extra=h)
    assert r.status_code == 401 and r.json == {"error": "key_proof_invalid"}


@pytest.mark.parametrize("off", [-301, 301])
def test_skew(w, reg, off):
    r = reg.call("GET", "/api/v1/devices", ts=int(w.clock.t) + off)
    assert r.status_code == 401 and r.json == {"error": "key_proof_skew"}


def test_body_is_signed(w, reg):
    body = {"to": "+61412345678", "text": "hello"}
    r = reg.call("POST", "/api/v1/messages", body)
    assert r.status_code == 202, r.json
    raw = json.dumps(body).encode()
    h = {"Authorization": "Bearer " + reg.token, "Content-Type": "application/json",
         **reg.sign("POST", "/api/v1/messages", json.dumps({"to": "+61412345678", "text": "evil"}).encode())}
    r = w.app.test_client().post("/api/v1/messages", data=raw, headers=h)
    assert r.status_code == 401 and r.json == {"error": "key_proof_invalid"}


def test_percent_encoded_query_and_path_are_signed_as_sent(w, reg):
    """The extension signs the request target as fetch sends it (still percent-encoded); WSGI decodes the path, the server signs
    the raw target (REQUEST_URI) and accepts the encodeURIComponent re-encoding when a server gives no raw target."""
    path = "/api/v1/messages?conversation=%2B61412345678&limit=5"
    r = reg.call("GET", path)
    assert r.status_code == 200, r.json
    # signing the DECODED query is not the same request
    h = reg.sign("GET", "/api/v1/messages?conversation=+61412345678&limit=5")
    assert reg.call("GET", path, proof=False, extra=h).json == {"error": "key_proof_invalid"}
    # an encoded id segment (GET /api/v1/messages/<job_id>): the raw target, and without REQUEST_URI/RAW_URI the re-encoding
    seg = "/api/v1/messages/%41bc%2B"
    r = reg.call("GET", seg)
    assert r.status_code in (403, 404) and r.json.get("error", "").startswith("key_proof") is False, r.json
    c = w.app.test_client()
    h = {"Authorization": "Bearer " + reg.token, **reg.sign("GET", "/api/v1/messages/Abc%2B")}
    environ = {"REQUEST_URI": "", "RAW_URI": ""}
    r = c.get(seg, headers=h, environ_overrides=environ)
    assert not r.json.get("error", "").startswith("key_proof"), r.json


def test_absolute_form_request_target(w, reg):
    h = {"Authorization": "Bearer " + reg.token, **reg.sign("GET", "/api/v1/devices")}
    r = w.app.test_client().get("/api/v1/devices", headers=h,
                                environ_overrides={"REQUEST_URI": "http://sms.example.com/api/v1/devices"})
    assert r.status_code == 200


def test_origin_check(reg):
    for origin in ("https://evil.example", "http://localhost", "null", "https://sms.example.com"):
        r = reg.call("GET", "/api/v1/devices", extra={"Origin": origin})
        assert r.status_code == 403 and r.json == {"error": "extension_token_origin"}, origin
    for origin in ("chrome-extension://abcdefghijklmnopabcdefghijklmnop", "moz-extension://0123-4567"):
        assert reg.call("GET", "/api/v1/devices", extra={"Origin": origin}).status_code == 200
    assert reg.call("GET", "/api/v1/devices").status_code == 200                    # no Origin: not refused by this check


def test_an_extension_token_without_a_key_never_authenticates(w):
    raw = "smsgw_" + "k" * 43
    w.ns.repos.tokens.create(ApiToken(id="e" * 32, account_id=w.acct.id, token_hash=hash_token(raw), scopes=("read", "send"),
                                      label="Browser extension (old)", created_ts=1, kind="extension"))
    r = w.app.test_client().get("/api/v1/devices", headers={"Authorization": "Bearer " + raw})
    assert r.status_code == 401 and r.json == {"error": "authentication required"}


def test_sign_out_needs_the_proof(reg):
    assert reg.call("DELETE", "/api/v1/tokens/current", proof=False).json == {"error": "key_proof_required"}
    r = reg.call("DELETE", "/api/v1/tokens/current")
    assert r.status_code == 200 and r.json == {"ok": True}
    assert reg.call("GET", "/api/v1/devices").status_code == 401


def test_revoked_token_is_plain_401(w, reg):
    w.client.delete(f"/api/v1/tokens/{reg.token_id}", headers=w.csrf)
    r = reg.call("GET", "/api/v1/devices", proof=False)
    assert r.status_code == 401 and r.json == {"error": "authentication required"}


def test_never_a_session_nor_a_web_page(w, reg):
    for path in ("/", "/tokens", "/login", "/api/v1/auth/csrf"):
        r = reg.call("GET", path)
        assert r.status_code == 403 and r.json == {"error": "extension_token_route_not_allowed"}, path


def test_token_views(w, reg):
    api_tok = w.client.post("/api/v1/tokens", headers=w.csrf, json={"scopes": ["read"], "label": "ci"}).json
    assert api_tok["kind"] == "api" and api_tok["bound"] is False and "key_thumbprint" not in api_tok
    rows = {t["id"]: t for t in w.client.get("/api/v1/tokens").json["tokens"]}
    e = rows[reg.token_id]
    assert e["kind"] == "extension" and e["bound"] is True and e["key_thumbprint"] == reg.thumb
    assert "bound_key" not in e and reg.pub not in json.dumps(rows)
    only = w.client.get("/api/v1/tokens?kind=extension").json["tokens"]
    assert [t["id"] for t in only] == [reg.token_id]
    assert {t["kind"] for t in w.client.get("/api/v1/tokens?kind=api").json["tokens"]} == {"api"}
    assert w.client.get("/api/v1/tokens?kind=other").status_code == 422
    r = w.client.post("/api/v1/tokens", headers=w.csrf, json={"scopes": ["read"], "kind": "extension"})
    assert r.status_code == 422 and r.json["error"] == "bad_kind"
    assert w.client.post("/api/v1/tokens", headers=w.csrf, json={"scopes": ["read"], "kind": "api"}).status_code == 201


def test_bob_cannot_revoke_or_list_alices_extension_token(w, reg):
    bob_cl, bob_csrf, _ = w.other_user("bob")
    assert bob_cl.delete(f"/api/v1/tokens/{reg.token_id}", headers=bob_csrf).status_code == 404
    assert reg.token_id not in bob_cl.get("/api/v1/tokens").get_data(as_text=True)
    assert reg.call("GET", "/api/v1/devices").status_code == 200
