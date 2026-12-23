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
    p2 = dict(_payload(), push_id="p2")
    assert seal_doorbell(PK, "p1", _payload()) != seal_doorbell(PK, "p2", p2)


def test_doorbell_push_id_mismatch_rejected():
    with pytest.raises(ValueError):
        seal_doorbell(PK, "p2", _payload())


def _raw(iv, plain, key=PK):
    import base64
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    ct = AESGCM(key).encrypt(iv, plain, None)
    return {"p": base64.b64encode(ct).decode(), "i": base64.b64encode(iv).decode()}


def test_open_doorbell_rejections():
    good = b"{}"
    iv = bytes(12)
    body = len(good).to_bytes(2, "big") + good
    assert open_doorbell(PK, _raw(iv, body + bytes(512 - len(body)))) == {}
    with pytest.raises(ValueError):  # bad base64
        open_doorbell(PK, {"p": "!!!", "i": "AAAA"})
    with pytest.raises(ValueError):  # iv length
        open_doorbell(PK, _raw(bytes(16), body + bytes(512 - len(body))))
    with pytest.raises(ValueError):  # length prefix too big
        open_doorbell(PK, _raw(iv, (511).to_bytes(2, "big") + bytes(510)))
    with pytest.raises(ValueError):  # non-zero padding
        open_doorbell(PK, _raw(iv, body + b"x" + bytes(512 - len(body) - 1)))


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


def test_server_key_rejects_weak_key(tmp_path):
    from cryptography.hazmat.primitives.asymmetric import rsa
    path = tmp_path / "weak.pem"
    path.write_bytes(rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    with pytest.raises(ValueError):
        ServerKey.load_or_create(path)


def test_server_key_create_race_loads_existing(tmp_path, monkeypatch):
    path = tmp_path / "race.pem"
    winner = ServerKey.load_or_create(tmp_path / "other.pem")
    path.write_bytes((tmp_path / "other.pem").read_bytes())
    real = os.path.exists
    monkeypatch.setattr("pathlib.Path.exists", lambda self: False if self == path else real(self))
    assert ServerKey.load_or_create(path).public_pem() == winner.public_pem()
