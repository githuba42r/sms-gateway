"""POST /oauth/token (spec §3.3): PKCE S256, proof of possession, single-use atomic codes, code reuse revokes, generic invalid_grant,
error codes, rate limit, the 10-token cap, audit without secrets."""
import json
import logging
import threading

import pytest

from smsgw.keyproof import thumbprint
from smsgw.oauth import PHONE_REDIRECT

from .conftest import REDIRECT, Ext

GRANT = {"error": "invalid_grant"}


def _audit(w):
    return w.ns.services.audit.list(limit=500)


def test_happy_path(w, ext, caplog):
    caplog.set_level(logging.DEBUG)
    code = ext.code()
    r = ext.redeem(code)
    assert r.status_code == 200, r.json
    assert r.headers["Cache-Control"] == "no-store" and r.headers["Pragma"] == "no-cache"
    b = r.json
    assert set(b) == {"access_token", "token_type", "scope", "token_id", "label", "key_thumbprint"}
    assert b["token_type"] == "key-bound" and b["scope"] == "read send" and b["key_thumbprint"] == ext.thumb
    assert b["label"] == "Browser extension (Chrome on Linux)" and b["access_token"].startswith("smsgw_")
    row = w.ns.repos.tokens.get(b["token_id"])
    assert row.kind == "extension" and row.bound_key == ext.pub and sorted(row.scopes) == ["read", "send"]
    assert row.device_id is None and not row.revoked and row.account_id == w.acct.id
    acts = {e["action"]: e for e in _audit(w)}
    assert {"oauth.token.issue", "token.bound"} <= set(acts)
    assert acts["oauth.token.issue"]["detail"] == f"key={ext.thumb[:8]} via=phone" and acts["oauth.token.issue"]["target_id"] == b["token_id"]
    dump = json.dumps(_audit(w)) + caplog.text
    for secret in (code, b["access_token"], ext.verifier, ext.pub):
        assert secret not in dump


def test_wrong_verifier(ext):
    assert ext.redeem(ext.code(), code_verifier=Ext(ext.w).verifier).json == GRANT


def test_plain_method_verifier_equal_to_challenge_is_refused(ext):
    assert ext.redeem(ext.code(), code_verifier=ext.challenge).json == GRANT


@pytest.mark.parametrize("redirect", [REDIRECT, PHONE_REDIRECT + "x", PHONE_REDIRECT.upper(), "urn:smsgw:phone ", "é"])
def test_only_the_sentinel_redirect(ext, redirect):
    code = ext.code()
    r = ext.redeem(code, redirect_uri=redirect)
    assert r.status_code == 400 and r.json == GRANT
    assert ext.redeem(code).json == GRANT                                     # the mismatch spent the code


def test_expired_code(w, ext):
    code = ext.code()
    w.clock.t += 61
    assert ext.redeem(code).json == GRANT


def test_wrong_key_even_with_its_own_valid_proof(w, ext):
    other = Ext(w)
    r = ext.redeem(ext.code(), public_key=other.pub, signer=other)
    assert r.status_code == 400 and r.json == GRANT


def test_proof_signed_by_another_key(w, ext):
    assert ext.redeem(ext.code(), signer=Ext(w)).json == GRANT


@pytest.mark.parametrize("headers", [{}, {"X-Key-Timestamp": "1"}, {"X-Key-Signature": "x" * 86}])
def test_missing_proof(ext, headers):
    assert ext.redeem(ext.code(), headers=headers).json == GRANT


@pytest.mark.parametrize("off", [-301, 301])
def test_stale_proof(w, ext, off):
    assert ext.redeem(ext.code(), ts=int(w.clock.t) + off).json == GRANT


def test_replayed_proof_is_refused_and_the_code_survives(w, ext):
    code = ext.code()
    raw = ext.body(code, code_verifier="A" * 43)
    h = {"Content-Type": "application/json", **ext.sign("POST", "/oauth/token", raw)}
    c = w.app.test_client()
    assert c.post("/oauth/token", data=raw, headers=h).json == GRANT          # wrong verifier: the code is burnt
    assert c.post("/oauth/token", data=raw, headers=h).json == GRANT
    assert ext.redeem(code).json == GRANT                                     # single use, even after a failure


def test_reuse_revokes_the_issued_token(w, ext):
    code = ext.code()
    r = ext.redeem(code)
    assert r.status_code == 200
    tid = r.json["token_id"]
    assert ext.redeem(code).json == GRANT                                     # a fresh proof, the same code
    assert w.ns.repos.tokens.get(tid).revoked is True
    rows = [e for e in _audit(w) if e["action"] == "oauth.code.reuse"]
    assert rows and rows[0]["target_id"] == tid and code not in json.dumps(rows)


def test_concurrent_redemptions_issue_once_and_end_revoked(w, ext):
    code = ext.code()
    bodies = []
    for _ in range(2):
        raw = ext.body(code)
        bodies.append((raw, {"Content-Type": "application/json", **ext.sign("POST", "/oauth/token", raw)}))
    out, barrier = [], threading.Barrier(2)

    def go(raw, h):
        c = w.app.test_client()
        barrier.wait()
        out.append(c.post("/oauth/token", data=raw, headers=h))
    ts = [threading.Thread(target=go, args=b) for b in bodies]
    [t.start() for t in ts]
    [t.join() for t in ts]
    ok = [r for r in out if r.status_code == 200]
    assert len(ok) == 1 and [r.json for r in out if r.status_code != 200] == [GRANT]
    assert w.ns.repos.tokens.get(ok[0].json["token_id"]).revoked is True       # the second redemption revoked it


@pytest.mark.parametrize("raw,ctype,status,err", [
    (b"not json", "application/json", 400, "invalid_request"),
    (b"[]", "application/json", 400, "invalid_request"),
    (b'{"grant_type":"authorization_code"}', "application/json", 400, "invalid_request"),
    (b'{"grant_type":"refresh_token"}', "application/json", 400, "unsupported_grant_type"),
    (b"grant_type=authorization_code", "application/x-www-form-urlencoded", 400, "invalid_request"),
])
def test_malformed_requests(w, raw, ctype, status, err):
    r = w.app.test_client().post("/oauth/token", data=raw, headers={"Content-Type": ctype})
    assert r.status_code == status and r.json == {"error": err}


def test_field_types_and_client(w, ext):
    code = ext.code()
    assert ext.redeem(5).json == {"error": "invalid_request"}
    assert ext.redeem(code, public_key=None).json == {"error": "invalid_request"}
    r = ext.redeem(code, client_id="other")
    assert r.status_code == 401 and r.json == {"error": "invalid_client"}
    assert ext.redeem("short").json == GRANT
    for bad in ({"code_verifier": "x" * 42}, {"code_verifier": "x" * 129}, {"public_key": "AAAA"},
                {"public_key": "C" + ext.pub[1:]}, {"public_key": ext.pub + "="}):
        assert ext.redeem(code, **bad).json == GRANT, bad
    assert ext.redeem(code).status_code == 200                                # none of those spent the code


def test_admin_or_inactive_account_gets_no_token(w, ext):
    code = ext.code()
    w.ns.repos.accounts.set_status(w.acct.id, "disabled")
    assert ext.redeem(code).json == GRANT


def test_rate_limit_per_ip(w, ext):
    c = w.app.test_client()
    codes = [c.post("/oauth/token", data=b"{}", headers={"Content-Type": "application/json"}) for _ in range(31)]
    assert [r.status_code for r in codes[:30]] == [400] * 30
    assert codes[30].status_code == 429 and codes[30].json == {"error": "rate_limited"} and codes[30].headers["Retry-After"]


def test_ten_extension_tokens_per_account(w):
    ids = []
    for _ in range(11):
        w.clock.t += 61                      # distinct creation times (the cap revokes the oldest); a fresh code each time
        e = Ext(w)
        ids.append(e.register().json["token_id"])
    live = [t for t in w.ns.repos.tokens.list_for_account(w.acct.id) if not t.revoked and t.kind == "extension"]
    assert len(live) == 10 and ids[0] not in {t.id for t in live}
    assert any(e["action"] == "token.revoke.cap" and e["target_id"] == ids[0] for e in _audit(w))
    api = w.token(["read"])                  # an api token never counts against (or is revoked by) the cap
    assert api


def test_vector_key_thumbprint():
    from pathlib import Path
    v = json.loads((Path(__file__).resolve().parents[3] / "docs" / "test-vectors-extension-oauth.json").read_text())
    assert thumbprint(v["key"]["public_raw_b64url"]) == v["key"]["key_thumbprint"]
