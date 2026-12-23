import json
import os
import stat

import pytest
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from smsgw.crypto.doorbell import open_doorbell, seal_doorbell
from smsgw.crypto.envelope import EnvelopeCrypto
from smsgw.crypto.signing import ServerKey
from . import vectors

MASTER = bytes(range(32))
PK = bytes([7]) * 32


def test_envelope_roundtrip_and_aad_mismatch_fails():
    e = EnvelopeCrypto(MASTER)
    blob = e.encrypt(b"hello", b"aad1")
    assert blob.startswith(b"v1")
    assert e.decrypt(blob, b"aad1") == b"hello"
    assert e.encrypt(b"hello", b"aad1") != blob
    with pytest.raises(InvalidTag):
        e.decrypt(blob, b"aad2")
    with pytest.raises(InvalidTag):
        EnvelopeCrypto(bytes(32)).decrypt(blob, b"aad1")


def test_envelope_rejects_bad_master_and_version():
    with pytest.raises(ValueError):
        EnvelopeCrypto(b"short")
    with pytest.raises(ValueError):
        EnvelopeCrypto(MASTER).decrypt(b"v9" + bytes(100), b"")


def test_rotate_rewraps_only_data_key():
    old, new = MASTER, bytes([9]) * 32
    blob = EnvelopeCrypto(old).encrypt(b"secret", b"a")
    rot = EnvelopeCrypto.rotate(old, new, blob)
    assert EnvelopeCrypto(new).decrypt(rot, b"a") == b"secret"
    with pytest.raises(InvalidTag):
        EnvelopeCrypto(old).decrypt(rot, b"a")
    assert len(rot) == len(blob)
    assert rot[-(len(blob) - 2 - 60):] == blob[-(len(blob) - 2 - 60):]  # nonce+ct untouched


def test_blind_index_stable_per_account_differs_across_accounts():
    e = EnvelopeCrypto(MASTER)
    a = e.blind_index("acc1", "+61400000000")
    assert a == e.blind_index("acc1", "+61400000000")
    assert a != e.blind_index("acc2", "+61400000000")
    assert a != e.blind_index("acc1", "+61400000001")
    assert len(a) == 64 and int(a, 16) >= 0
    assert a != EnvelopeCrypto(bytes(32)).blind_index("acc1", "+61400000000")


def _payload(extra=""):
    return {"v": 1, "type": "ping", "server_url": "https://x/" + extra,
            "push_id": "p1", "challenge_key": "c"}


def test_doorbell_constant_size():
    m1 = seal_doorbell(PK, "p1", _payload())
    m2 = seal_doorbell(PK, "p1", _payload("y" * 200))
    assert set(m1) == {"p", "i"}
    assert len(m1["p"]) == len(m2["p"])
    assert open_doorbell(PK, m2) == _payload("y" * 200)


def test_doorbell_retry_identical():
    assert seal_doorbell(PK, "p1", _payload()) == seal_doorbell(PK, "p1", _payload())
    assert seal_doorbell(PK, "p1", _payload()) != seal_doorbell(PK, "p2", _payload())


def test_doorbell_wrong_key_rejected():
    m = seal_doorbell(PK, "p1", _payload())
    with pytest.raises(InvalidTag):
        open_doorbell(bytes([8]) * 32, m)


def test_doorbell_oversize_rejected():
    with pytest.raises(ValueError):
        seal_doorbell(PK, "p1", _payload("z" * 600))


def test_signature_verifies_with_public_key(tmp_path):
    path = tmp_path / "k" / "server.pem"
    k = ServerKey.load_or_create(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    import base64
    sig = base64.b64decode(k.sign(b"manifest"))
    pub = serialization.load_pem_public_key(k.public_pem().encode())
    assert pub.key_size == 3072
    pub.verify(sig, b"manifest", padding.PKCS1v15(), hashes.SHA256())
    with pytest.raises(InvalidSignature):
        pub.verify(sig, b"other", padding.PKCS1v15(), hashes.SHA256())
    k2 = ServerKey.load_or_create(path)
    assert k2.public_pem() == k.public_pem()


def test_vectors_file_matches_current_output():
    assert json.loads(vectors.VECTORS_PATH.read_text()) == vectors.build()
