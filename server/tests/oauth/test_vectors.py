"""docs/test-vectors-extension-oauth.json (shared with the extension tests): the key, PKCE pairs, signing strings and signatures, and
the redirect URI shapes all agree with the server code."""
import hashlib
import json
from pathlib import Path

from smsgw.keyproof import KeyProof, b64url_decode, parse_public_key, signing_string, thumbprint, verify_raw
from smsgw.oauth import s256, valid_redirect

V = json.loads((Path(__file__).resolve().parents[3] / "docs" / "test-vectors-extension-oauth.json").read_text())


def test_key():
    k = V["key"]
    assert "TEST ONLY" in k["_comment"] and any("TEST ONLY" in c for c in V["_comment"])
    pub = parse_public_key(k["public_raw_b64url"])
    n = pub.public_numbers()
    assert b64url_decode(k["jwk"]["x"]) == n.x.to_bytes(32, "big") and b64url_decode(k["jwk"]["y"]) == n.y.to_bytes(32, "big")
    assert k["jwk"]["d"] == k["private_d_b64url"]
    assert thumbprint(k["public_raw_b64url"]) == k["key_thumbprint"]


def test_pkce_pairs_including_rfc7636_appendix_b():
    pairs = V["pkce"]["pairs"]
    assert pairs[0]["code_verifier"] == "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pairs[0]["code_challenge"] == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    for p in pairs:
        assert s256(p["code_verifier"]) == p["code_challenge"]


def test_proof_cases():
    key = parse_public_key(V["key"]["public_raw_b64url"])
    for c in V["proofs"]["cases"]:
        body = c["body"].encode()
        assert hashlib.sha256(body).hexdigest() == c["body_sha256_hex"]
        ss = signing_string(c["method"], c["path_with_query"], body, str(c["timestamp"]))
        assert ss.decode() == c["signing_string"]
        assert verify_raw(key, c["signature_b64url"], ss)
        assert not verify_raw(key, c["signature_b64url"], ss + b"x")
        kp = KeyProof()
        h = {"X-Key-Timestamp": str(c["timestamp"]), "X-Key-Signature": c["signature_b64url"]}
        assert kp.check(V["key"]["public_raw_b64url"], h, c["method"], (c["path_with_query"],), body, c["timestamp"], "v") is None
        assert kp.check(V["key"]["public_raw_b64url"], h, c["method"], (c["path_with_query"],), body, c["timestamp"], "v") \
            == "key_proof_invalid"                                   # the replay memory


def test_token_case_body_is_a_valid_token_request():
    b = json.loads(V["proofs"]["cases"][0]["body"])
    assert b["client_id"] == "smsgw-extension" and b["public_key"] == V["key"]["public_raw_b64url"]
    assert s256(b["code_verifier"]) == V["pkce"]["pairs"][1]["code_challenge"] and valid_redirect(b["redirect_uri"])


def test_redirect_uris():
    assert all(valid_redirect(u) for u in V["redirect_uris"]["valid"])
    assert not any(valid_redirect(u) for u in V["redirect_uris"]["invalid"])
