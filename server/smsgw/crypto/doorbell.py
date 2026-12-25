"""Constant-size encrypted push 'doorbell': {"p": ciphertext b64, "i": iv b64}."""
import base64
import hashlib
import hmac
import json

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PAD_SIZE = 512
# Doorbell types. ``contacts`` (Task 41) asks the phone to upload its contacts snapshot; the payload is otherwise
# unchanged. Older apps do not know it and ignore it.
# ``contacts_apply`` (Task 58) asks the phone to fetch and apply pending contact changes made in the web app.
# ``unpair`` (Task 43) tells the phone the owner removed it from the server: it wipes its local pairing.
# ``auth`` / ``auth_resolved`` (phone sign-in, docs/superpowers/specs/2026-12-25-phone-auth-design.md §3.5): a sign-in approval
# request for the phone (carries rid, ts, aid, n, st, exp, m) and "that request is resolved, cancel its notification" (rid).
DOORBELL_TYPES = ("send", "sync", "ping", "contacts", "contacts_apply", "unpair", "auth", "auth_resolved", "notice")


def _iv(push_key: bytes, push_id: str) -> bytes:
    return hmac.new(push_key, push_id.encode(), hashlib.sha256).digest()[:12]


def seal_doorbell(push_key: bytes, push_id: str, payload: dict) -> dict:
    if len(push_key) != 32:
        raise ValueError("push_key must be 32 bytes")
    if payload.get("type") not in DOORBELL_TYPES:
        raise ValueError(f"unknown doorbell type (expected one of {', '.join(DOORBELL_TYPES)})")
    if payload.get("push_id") != push_id:
        raise ValueError("payload push_id must equal push_id (IV is derived from it)")
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    if 2 + len(body) > PAD_SIZE:
        raise ValueError("doorbell payload exceeds padded size")
    plain = len(body).to_bytes(2, "big") + body
    plain += bytes(PAD_SIZE - len(plain))
    iv = _iv(push_key, push_id)
    ct = AESGCM(push_key).encrypt(iv, plain, None)
    return {"p": base64.b64encode(ct).decode(), "i": base64.b64encode(iv).decode()}


def open_doorbell(push_key: bytes, msg: dict) -> dict:
    iv = base64.b64decode(msg["i"], validate=True)
    if len(iv) != 12:
        raise ValueError("IV must be 12 bytes")
    plain = AESGCM(push_key).decrypt(iv, base64.b64decode(msg["p"], validate=True), None)
    n = int.from_bytes(plain[:2], "big")
    if len(plain) != PAD_SIZE or n > PAD_SIZE - 2:
        raise ValueError("bad doorbell length prefix")
    if any(plain[2 + n:]):
        raise ValueError("non-zero doorbell padding")
    return json.loads(plain[2:2 + n])
