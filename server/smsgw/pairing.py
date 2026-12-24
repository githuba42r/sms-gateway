"""QR / one-time-code pairing and device registration."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from .crypto.envelope import EnvelopeCrypto
from .db.repos import Conflict, Device, PairingToken, Repos, Sim
from .db.sql_common import new_id

TTL_S = 15 * 60
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no I L O 0 1
CODE_LEN = 8
DEVICE_AUTH_PREFIX = "smsgwd_"
MAX_SIMS = 8


class PairingError(Exception):
    status = 400


class UnknownToken(PairingError):
    status = 404


class TokenUsedOrExpired(PairingError):
    status = 410


class BadRequest(PairingError):
    status = 400


@dataclass(frozen=True)
class PairingQr:
    token: str
    code: str
    payload_json: str
    expires: int


@dataclass(frozen=True)
class Registration:
    device_id: str
    device_auth: str
    push_key_b64: str


def sha256_hex(s: str | bytes) -> str:
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()


def normalize_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch not in " -")


def load_public_key(spec: str):
    """PEM or base64 SPKI DER -> EC P-256 or RSA (>=2048) public key; else BadRequest."""
    try:
        raw = spec.strip().encode()
        if raw.startswith(b"-----BEGIN"):
            key = serialization.load_pem_public_key(raw)
        else:
            key = serialization.load_der_public_key(base64.b64decode(raw, validate=True))
    except (ValueError, binascii.Error, TypeError, Exception) as e:  # cryptography raises varied errors
        raise BadRequest("invalid device_pubkey") from e
    if isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1):
        return key
    if isinstance(key, rsa.RSAPublicKey) and key.key_size >= 2048:
        return key
    raise BadRequest("device_pubkey must be EC P-256 or RSA >= 2048")


def public_pem(key) -> str:
    return key.public_bytes(serialization.Encoding.PEM,
                            serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def verify_signature(key, signature_b64: str, data: bytes) -> bool:
    try:
        sig = base64.b64decode(signature_b64, validate=True)
        if isinstance(key, rsa.RSAPublicKey):
            key.verify(sig, data, padding.PKCS1v15(), hashes.SHA256())
        else:
            key.verify(sig, data, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, binascii.Error, TypeError):
        return False


class PairingService:
    def __init__(self, repos: Repos, crypto: EnvelopeCrypto, master_key: bytes,
                 server_url: str, server_public_pem: str,
                 now: Callable[[], float] = time.time):
        self._r = repos
        self._crypto = crypto
        self._master = master_key
        self._server_url = server_url
        self._pem = server_public_pem
        self._now = now

    # codes are low-entropy, so they are stored as a keyed hash (fits the 32-char column)
    def _code_hash(self, code: str) -> str:
        return hmac.new(self._master, b"smsgw|pairing-code|" + normalize_code(code).encode(),
                        hashlib.sha256).hexdigest()[:32]

    def issue(self, account_id: str) -> PairingQr:
        now = int(self._now())
        expires = now + TTL_S
        for _ in range(5):
            token = secrets.token_urlsafe(32)
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
            try:
                self._r.pairing.create(PairingToken(id=new_id(), account_id=account_id,
                                                    token_hash=sha256_hex(token),
                                                    code=self._code_hash(code), expires_ts=expires))
                break
            except Conflict:
                continue
        else:  # pragma: no cover
            raise RuntimeError("could not allocate a pairing code")
        payload = self.public_payload()
        payload.update(token=token, expires=expires)
        return PairingQr(token, code, json.dumps(payload, separators=(",", ":")), expires)

    def public_payload(self) -> dict[str, Any]:
        """The non-secret part of the QR payload (also served by GET /device/bootstrap): one builder, no drift."""
        payload: dict[str, Any] = {"v": 1, "server_url": self._server_url, "pk": self._pem}
        fcm = self._fcm_options()
        if fcm:
            payload["fcm"] = fcm
        return payload

    def _fcm_options(self) -> Optional[dict]:
        raw = self._r.settings.get("fcm_client_options")
        if not raw:
            return None
        try:
            d = json.loads(raw)
        except ValueError:
            return None
        keys = ("projectId", "applicationId", "apiKey", "gcmSenderId")
        return {k: d[k] for k in keys if k in d} if isinstance(d, dict) else None

    def _lookup(self, token_or_code: str) -> PairingToken:
        pt = self._r.pairing.by_hash(sha256_hex(token_or_code))
        if pt is None:
            pt = self._r.pairing.by_code(self._code_hash(token_or_code))
        if pt is None:
            raise UnknownToken("unknown pairing token")
        if pt.used or pt.expires_ts <= int(self._now()):
            raise TokenUsedOrExpired("pairing token used or expired")
        return pt

    def register(self, body: dict) -> Registration:
        def s(name: str, max_len: int = 4096) -> str:
            v = body.get(name)
            if not isinstance(v, str) or not v.strip() or len(v) > max_len:
                raise BadRequest(f"{name} is required")
            return v

        proof = body.get("token") if body.get("token") else body.get("code")
        if not isinstance(proof, str) or not proof.strip():
            raise BadRequest("token or code is required")
        proof = proof.strip()
        fcm_token, name = s("fcm_token"), s("name", 150)
        key = load_public_key(s("device_pubkey", 8192))
        signature = s("signature")
        sims = self._parse_sims(body.get("sims", []))

        pt = self._lookup(proof)
        if not verify_signature(key, signature, f"{fcm_token}|{proof}".encode()):
            raise BadRequest("bad signature")
        if not self._r.pairing.consume(pt.id, int(self._now())):
            raise TokenUsedOrExpired("pairing token used or expired")

        device_id = new_id()
        aad = device_id.encode()
        push_key = secrets.token_bytes(32)
        device_auth = DEVICE_AUTH_PREFIX + secrets.token_urlsafe(32)
        dev = Device(id=device_id, account_id=pt.account_id, name=name, fcm_token=fcm_token,
                     device_pubkey=public_pem(key), device_auth_hash=sha256_hex(device_auth),
                     push_key_enc=self._crypto.encrypt(push_key, aad), status="active",
                     default_sim=sims[0][0] if sims else None, created_ts=int(self._now()))
        sim_rows = [Sim(device_id=device_id, subscription_id=sid,
                        number_enc=self._crypto.encrypt(num.encode(), aad) if num else None,
                        label=label, is_default=(i == 0))
                    for i, (sid, num, label) in enumerate(sims)]
        self._r.devices.create(dev, sim_rows)
        return Registration(device_id, device_auth, base64.b64encode(push_key).decode())

    @staticmethod
    def _parse_sims(raw: Any) -> list[tuple[int, str, Optional[str]]]:
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or len(raw) > MAX_SIMS:
            raise BadRequest("invalid sims")
        out, seen = [], set()
        for item in raw:
            if not isinstance(item, dict):
                raise BadRequest("invalid sims")
            sid, num, label = item.get("subscription_id"), item.get("number") or "", item.get("label")
            if not isinstance(sid, int) or isinstance(sid, bool) or sid in seen:
                raise BadRequest("invalid sim subscription_id")
            if not isinstance(num, str) or len(num) > 64 or not (label is None or isinstance(label, str)):
                raise BadRequest("invalid sim")
            seen.add(sid)
            out.append((sid, num.strip(), label[:150] if label else None))
        return out
