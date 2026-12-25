"""Proof of possession for browser-bound (key-bound) API tokens (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §2, §3.4).

The browser extension holds a non-extractable ECDSA P-256 key. Its public key is the 65-byte uncompressed point (``04||X||Y``),
base64url without padding; its *thumbprint* is base64url(SHA-256(those 65 bytes)). Every request made with a bound token carries
``X-Key-Timestamp: <unix s>`` and ``X-Key-Signature: <b64url raw r||s>`` over ``METHOD|<path>[?<query>]|sha256hex(body)|<ts>``.
An exact repeat of a verified signature inside the skew window is refused (the same ``SeenSignatures`` memory as device requests).
Nothing here logs a key, a signature or a token.
"""
from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import quote, urlsplit
from typing import Iterable, Mapping, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from .deviceauth import SKEW_S, SeenSignatures

TS_HEADER = "X-Key-Timestamp"
SIG_HEADER = "X-Key-Signature"
_B64URL = re.compile(r"^[A-Za-z0-9_-]*$")
_TS = re.compile(r"^[0-9]{1,12}$")
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551     # P-256 group order


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64url_decode(s: str) -> Optional[bytes]:
    """Strict, canonical, unpadded base64url; None for anything else."""
    if not isinstance(s, str) or not _B64URL.match(s) or len(s) % 4 == 1:
        return None
    try:
        raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError):
        return None
    return raw if b64url(raw) == s else None


def parse_public_key(spec: object) -> Optional[ec.EllipticCurvePublicKey]:
    """The 65-byte uncompressed P-256 point (base64url) -> a public key; None when malformed or not on the curve."""
    raw = b64url_decode(spec) if isinstance(spec, str) and len(spec) == 87 else None
    if raw is None or len(raw) != 65 or raw[0] != 4:
        return None
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError:
        return None


def thumbprint(public_key_b64: str) -> str:
    raw = b64url_decode(public_key_b64)
    if raw is None:
        raise ValueError("bad public key")
    return b64url(hashlib.sha256(raw).digest())


def signing_string(method: str, path: str, body: bytes, ts: str) -> bytes:
    return f"{method.upper()}|{path}|{hashlib.sha256(body).hexdigest()}|{ts}".encode()


def verify_raw(key: ec.EllipticCurvePublicKey, sig_b64: str, msg: bytes) -> bool:
    sig = b64url_decode(sig_b64) if isinstance(sig_b64, str) and len(sig_b64) == 86 else None
    if sig is None or len(sig) != 64:
        return False
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    if not (0 < r < _N and 0 < s < _N):
        return False
    try:
        key.verify(encode_dss_signature(r, s), msg, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False


def request_paths(req) -> tuple:
    """The accepted spellings of ``<path>[?<query>]`` for the signing string, first the request target exactly as the client sent
    it, still percent-encoded (``REQUEST_URI`` from waitress and the werkzeug test client, ``RAW_URI`` from gunicorn / the dev
    server; an absolute-form target is cut to its path). When a server or proxy gives no raw target, the decoded path re-encoded
    the way ``encodeURIComponent`` encodes each segment, and the decoded path itself, are accepted. The query string is never
    decoded by WSGI, so it is used as received. A trailing bare ``?`` is dropped."""
    out = []
    raw = req.environ.get("REQUEST_URI") or req.environ.get("RAW_URI")
    if isinstance(raw, str) and raw:
        if not raw.startswith("/"):
            parts = urlsplit(raw)
            raw = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        out.append(raw[:-1] if raw.endswith("?") else raw)
    qs = req.query_string.decode("latin-1")
    tail = ("?" + qs) if qs else ""
    for p in (quote(req.path, safe="/!*'()") + tail, req.path + tail):
        if p not in out:
            out.append(p)
    return tuple(out)


class KeyProof:
    """Checks the proof headers of one request against a stored public key. Per process, like the rate limiters."""

    def __init__(self, seen: Optional[SeenSignatures] = None):
        self._seen = seen or SeenSignatures()

    def check(self, public_key_b64: str, headers: Mapping[str, str], method: str, paths: Iterable[str], body: bytes,
              now: float, replay_id: str) -> Optional[str]:
        """None when the proof is good, else ``key_proof_required`` | ``key_proof_skew`` | ``key_proof_invalid``.

        ``paths``: the accepted ``<path>[?<query>]`` spellings (normally one: the request as received). ``replay_id`` scopes the
        replay memory (the token id, or the key thumbprint before a token exists)."""
        ts, sig = headers.get(TS_HEADER), headers.get(SIG_HEADER)
        if not ts or not sig:
            return "key_proof_required"
        if not _TS.match(ts):
            return "key_proof_invalid"
        t = int(ts)
        if abs(now - t) > SKEW_S:
            return "key_proof_skew"
        key = parse_public_key(public_key_b64)
        if key is None:
            return "key_proof_invalid"
        if not any(verify_raw(key, sig, signing_string(method, p, body, ts)) for p in paths):
            return "key_proof_invalid"
        if not self._seen.first_use("key:" + replay_id, sig, t + SKEW_S, now):
            return "key_proof_invalid"                          # an identical signature already accepted
        return None


__all__ = ["KeyProof", "TS_HEADER", "SIG_HEADER", "b64url", "b64url_decode", "parse_public_key", "thumbprint",
           "signing_string", "verify_raw", "request_paths"]
