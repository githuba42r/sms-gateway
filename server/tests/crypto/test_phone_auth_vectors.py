import base64
import json

from smsgw.crypto.doorbell import PAD_SIZE, open_doorbell, seal_doorbell
from smsgw.crypto.envelope import EnvelopeCrypto
from smsgw.pairing import load_public_key, verify_signature

from .vectors_phone_auth import VECTORS_PATH, build

V = json.loads(VECTORS_PATH.read_text())


def test_vectors_file_matches_the_implementation():
    assert V == build(), "regenerate: python tests/crypto/vectors_phone_auth.py"


def test_doorbells_open_and_reseal_byte_identically():
    for v in V["doorbell"]:
        key = base64.b64decode(v["push_key_b64"])
        assert open_doorbell(key, v["expected"]) == v["payload"]
        assert seal_doorbell(key, v["push_id"], v["payload"]) == v["expected"]       # deterministic per push_id (D13)
        plain = json.dumps(v["payload"], sort_keys=True, separators=(",", ":"))
        assert len(plain) + 2 <= PAD_SIZE
    auth = V["doorbell"][0]["payload"]
    assert sorted(auth) == ["aid", "challenge_key", "exp", "m", "n", "push_id", "rid", "server_url", "st", "ts", "type", "v"]
    assert sorted(V["doorbell"][1]["payload"]) == ["challenge_key", "push_id", "rid", "server_url", "type", "v"]
    assert len(json.dumps(auth, sort_keys=True, separators=(",", ":"))) < 400                # ~330 bytes, fits the pad


def test_decision_signature_verifies_with_the_standard_device_check():
    d = V["decision"]
    import hashlib
    assert hashlib.sha256(d["body"].encode()).hexdigest() == d["body_sha256_hex"]
    assert d["signed_string"] == f"POST|{d['path']}|{d['body_sha256_hex']}|{d['timestamp']}"
    assert verify_signature(load_public_key(d["device_public_key_pem"]), d["signature_b64"], d["signed_string"].encode())
    body = json.loads(d["body"])
    assert sorted(body) == ["account_id", "chosen_number", "decided_ts", "decision", "mobile", "state", "uv"]


def test_login_bidx_vector():
    b = V["login_bidx"]
    assert EnvelopeCrypto(base64.b64decode(b["master_key_b64"])).login_bidx(b["value"]) == b["bidx_hex"]
    assert all(x["e164"] == "+61412345678" for x in V["identifier"])


def test_other_vector_files_do_not_mention_auth_types():
    from .vectors import VECTORS_PATH as ORIG
    assert '"auth"' not in ORIG.read_text() and "auth_resolved" not in ORIG.read_text()
