"""Envelope encryption: per-record data key wrapped by a 32-byte master key.

Blob layout: b"v1" || wrapped data key (12 nonce + 32 key + 16 tag = 60) || nonce (12) || ct+tag.
"""
import hashlib
import hmac
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = b"v1"
_WRAPPED_LEN = 12 + 32 + 16
_NONCE_LEN = 12
_HEADER = len(VERSION) + _WRAPPED_LEN


def _check_master(key: bytes) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
        raise ValueError("master key must be exactly 32 bytes")
    return bytes(key)


def _unwrap(master: bytes, blob: bytes) -> bytes:
    if blob[:2] != VERSION or len(blob) < _HEADER + _NONCE_LEN + 16:
        raise ValueError("unsupported or truncated blob")
    w = blob[2:_HEADER]
    return AESGCM(master).decrypt(w[:12], w[12:], VERSION)


def _wrap(master: bytes, data_key: bytes) -> bytes:
    n = os.urandom(12)
    return n + AESGCM(master).encrypt(n, data_key, VERSION)


LOGIN_BIDX_INFO = b"smsgw|login-bidx"


def login_bidx_key(master_key: bytes) -> bytes:
    """Server-wide key of the sign-in lookup index (phone sign-in, spec D5): HKDF-SHA256(master_key, info="smsgw|login-bidx")."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=LOGIN_BIDX_INFO).derive(_check_master(master_key))


def login_bidx_with_key(key: bytes, value: str) -> str:
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


class EnvelopeCrypto:
    def __init__(self, master_key: bytes):
        self._master = _check_master(master_key)
        self._login_key = login_bidx_key(self._master)

    def login_bidx(self, value: str) -> str:
        """Server-wide HMAC lookup index (hex) of a normalised E.164 number (or of ``"email|" + email_norm`` for the
        identifier rate-limit bucket). Server-wide on purpose: sign-in must find the account before it knows it."""
        return login_bidx_with_key(self._login_key, value)

    def encrypt(self, plain: bytes, aad: bytes) -> bytes:
        data_key = AESGCM.generate_key(256)
        nonce = os.urandom(_NONCE_LEN)
        ct = AESGCM(data_key).encrypt(nonce, plain, aad)
        return VERSION + _wrap(self._master, data_key) + nonce + ct

    def decrypt(self, blob: bytes, aad: bytes) -> bytes:
        data_key = _unwrap(self._master, blob)
        nonce = blob[_HEADER:_HEADER + _NONCE_LEN]
        return AESGCM(data_key).decrypt(nonce, blob[_HEADER + _NONCE_LEN:], aad)

    def blind_index(self, account_id: str, number: str) -> str:
        """Per-account HMAC of the (already normalised) number, hex."""
        acct_key = hmac.new(self._master, b"blind-index|" + account_id.encode(),
                            hashlib.sha256).digest()
        return hmac.new(acct_key, number.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def rotate(old_master: bytes, new_master: bytes, blob: bytes) -> bytes:
        """Re-wrap only the data key under the new master; nonce+ct unchanged."""
        data_key = _unwrap(_check_master(old_master), blob)
        return VERSION + _wrap(_check_master(new_master), data_key) + blob[_HEADER:]
