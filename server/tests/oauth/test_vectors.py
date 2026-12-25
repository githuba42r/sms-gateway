"""docs/test-vectors-extension-oauth.json (shared with the extension tests): the key, PKCE pairs, signing strings and signatures all
agree with the server code; the token request uses the phone grant's sentinel redirect."""
import hashlib
import json
from pathlib import Path

from smsgw.keyproof import KeyProof, b64url_decode, parse_public_key, signing_string, thumbprint, verify_raw
from smsgw.oauth import PHONE_REDIRECT, s256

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
    assert s256(b["code_verifier"]) == V["pkce"]["pairs"][1]["code_challenge"] and b["redirect_uri"] == PHONE_REDIRECT


def test_no_redirect_uri_shapes_any_more():
    assert "redirect_uris" not in V                       # the browser-window flow is gone (spec §9, user ruling)
