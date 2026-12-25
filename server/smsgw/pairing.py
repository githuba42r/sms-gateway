"""QR / one-time-code pairing and device registration."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from .crypto.envelope import EnvelopeCrypto
from .db.repos import Conflict, Device, NumberConflict, PairingSpent, PairingToken, Repos, Sim
from .db.sql_common import new_id

TTL_S = 15 * 60
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no I L O 0 1
CODE_LEN = 8
DEVICE_AUTH_PREFIX = "smsgwd_"
MAX_SIMS = 8
HARDWARE_ID_RE = re.compile(r"[0-9a-f]{64}")
# the real FCM registration token alphabet (ASCII only: no whitespace, control, zero-width or bidi characters); one
# rule for pairing/register and PUT /device/fcm-token (Task 39)
FCM_TOKEN_RE = re.compile(r"[A-Za-z0-9_:\-]{20,4096}")

log = logging.getLogger(__name__)


def valid_fcm_token(token: Any) -> bool:
    return isinstance(token, str) and FCM_TOKEN_RE.fullmatch(token) is not None


def token_shape(token: Any) -> str:
    """A loggable description of a rejected FCM token: its length and the CLASSES of characters it contains, never
    the characters themselves, so a future change of Google's token format is visible in the log."""
    if not isinstance(token, str):
        return f"type={type(token).__name__}"
    classes = set()
    for ch in token:
        if ch.isascii() and (ch.isalnum() or ch in "_:-"):
            classes.add("alphabet")
        elif ch.isascii() and ch.isspace():
            classes.add("ascii_space")
        elif ch.isascii() and ch.isprintable():
            classes.add("ascii_punct")
        elif ch.isascii():
            classes.add("ascii_control")
        else:
            classes.add("non_ascii")
    return f"len={len(token)} classes={','.join(sorted(classes)) or 'none'}"


class PairingError(Exception):
    status = 400


class UnknownToken(PairingError):
    status = 404


class TokenUsedOrExpired(PairingError):
    status = 410


class BadRequest(PairingError):
    status = 400


class InvalidHardwareId(PairingError):
    status = 422


class BadFcmToken(PairingError):
    status = 422


class DeviceBlocked(PairingError):
    """Re-pairing a device an administrator blocked must not unblock it."""
    status = 403


NUMBER_ELSEWHERE_MESSAGE = ("This phone number is already registered on another account. "
                            "Contact the server administrator.")


class NumberRegisteredElsewhere(PairingError):
    """Task 74b: one of the phone's numbers (or the phone itself) is registered on another account. Nothing was written and the
    pairing code stays unspent (the holder must remove the device first; the admin sees an audit entry)."""
    status = 409

    def __init__(self, holders=()):
        super().__init__("number_registered_elsewhere")
        self.holders = tuple(holders)


@dataclass(frozen=True)
class PairingQr:
    token: str
    code: str
    payload_json: str
    expires: int
    pairing_id: str = ""
    qr_text: str = ""


@dataclass(frozen=True)
class Registration:
    device_id: str
    device_auth: str
    push_key_b64: str
    account_id: str = ""
    repaired: bool = False
    pairing_id: str = ""
    name: str = ""


def sha256_hex(s: str | bytes) -> str:
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()


def pair_url(public_url: str, code: str) -> str:
    """The compact pairing QR text (Task 48): ``<scheme>://<host[:port]>/pair#code=<CODE>``. The code travels in the
    URL fragment, which browsers never send, so no server or proxy log can hold it. The app reads host and code from it
    and fetches the rest (server key, push settings) from GET /api/v1/device/bootstrap."""
    parts = urlsplit(public_url.strip())
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}/pair#code={code}"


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
        self.live = None           # LiveHub (Task 48), attached by create_app
        self.region = "AU"         # DEFAULT_REGION for the SIM login index (phone sign-in), set by Services.build
        self.conflicts = None      # NumberConflictService (Task 74b), attached by create_app

    def _publish(self, account_id: str, event: str, data: dict, device_id: Optional[str] = None) -> None:
        if self.live is not None:
            self.live.publish(account_id, event, data, device_id)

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
            pid = new_id()
            try:
                self._r.pairing.create(PairingToken(id=pid, account_id=account_id,
                                                    token_hash=sha256_hex(token),
                                                    code=self._code_hash(code), expires_ts=expires))
                break
            except Conflict:
                continue
        else:  # pragma: no cover
            raise RuntimeError("could not allocate a pairing code")
        payload = self.public_payload()
        payload.update(token=token, expires=expires)
        if self.live is not None:
            self.live.track_pairing(pid, account_id, expires)
        return PairingQr(token, code, json.dumps(payload, separators=(",", ":")), expires, pid,
                         pair_url(self._server_url, code))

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
        fcm_token, name = s("fcm_token", 8192), s("name", 150)
        if not valid_fcm_token(fcm_token):      # before the code is looked up or spent
            log.warning("pairing: register refused a malformed fcm_token (%s)", token_shape(fcm_token))
            raise BadFcmToken("bad_fcm_token")
        key = load_public_key(s("device_pubkey", 8192))
        signature = s("signature")
        sims = self._parse_sims(body.get("sims", []))
        try:                                                    # MMS: caps + per-SIM carrier limit (spec §3.5)
            from .mms import parse_caps, parse_mms_limits
            caps, limits = parse_caps(body.get("caps")), parse_mms_limits(body.get("sims", []))
        except ValueError as e:
            raise BadRequest(str(e)) from None

        hw = body.get("hardware_id")
        if hw is not None and not (isinstance(hw, str) and HARDWARE_ID_RE.fullmatch(hw)):
            raise InvalidHardwareId("hardware_id must be 64 lowercase hex characters")

        pt = self._lookup(proof)
        if not verify_signature(key, signature, f"{fcm_token}|{proof}".encode()):
            raise BadRequest("bad signature")
        existing = self._r.devices.by_hardware_id(pt.account_id, hw) if hw else None
        if existing is not None and existing.status == "blocked":
            raise DeviceBlocked("device_blocked")   # before the code is spent: the user can pair another phone

        # Task 74b: the uniqueness check, the code's consumption and the device write are ONE transaction (number lock row):
        # a refusal (number or phone registered on another account) writes nothing and leaves the code unspent
        now = int(self._now())
        push_key = secrets.token_bytes(32)
        device_auth = DEVICE_AUTH_PREFIX + secrets.token_urlsafe(32)
        try:
            for _ in range(3):
                if existing is None:
                    device_id = new_id()
                    dev = Device(id=device_id, account_id=pt.account_id, name=name, fcm_token=fcm_token,
                                 device_pubkey=public_pem(key), device_auth_hash=sha256_hex(device_auth),
                                 push_key_enc=self._crypto.encrypt(push_key, device_id.encode()), status="active",
                                 default_sim=sims[0][0] if sims else None, created_ts=now,
                                 hardware_id=hw, caps=caps)
                    try:
                        self._r.devices.create(dev, self._sim_rows(device_id, sims, sims[0][0] if sims else None, limits),
                                               claim_default=True, pairing_id=pt.id, consume_at=now, exclusive=True)
                    except Conflict:   # lost the race for this (account, hardware_id): update the winner
                        existing = self._r.devices.by_hardware_id(pt.account_id, hw)
                        continue
                    return self._paired(Registration(device_id, device_auth, base64.b64encode(push_key).decode(),
                                                     pt.account_id, False, pt.id, name))
                if existing.status == "blocked":
                    raise DeviceBlocked("device_blocked")
                ids = {x[0] for x in sims}
                default = existing.default_sim if existing.default_sim in ids else (sims[0][0] if sims else None)
                values = dict(fcm_token=fcm_token, device_pubkey=public_pem(key),
                              device_auth_hash=sha256_hex(device_auth),
                              push_key_enc=self._crypto.encrypt(push_key, existing.id.encode()), status="active",
                              default_sim=default, last_heartbeat_ts=None, heartbeat_interval_s=None, battery=None,
                              network=None, app_version=None, unrestricted_battery=None, probe_sent_ts=None,
                              offline_notified=False, caps=caps)
                # the same hardware on the SAME account: an in-place update (the account's own numbers never conflict)
                if self._r.devices.repair(existing.id, values, self._sim_rows(existing.id, sims, default, limits),
                                          now, claim_default_for=pt.account_id, pairing_id=pt.id, consume_at=now,
                                          exclusive_for=pt.account_id):
                    return self._paired(Registration(existing.id, device_auth, base64.b64encode(push_key).decode(),
                                                     pt.account_id, True, pt.id, name))
                existing = self._r.devices.by_hardware_id(pt.account_id, hw)   # blocked or deleted meanwhile
        except PairingSpent:
            raise TokenUsedOrExpired("pairing token used or expired") from None
        except NumberConflict as e:
            if self.conflicts is not None:
                self.conflicts.refused(pt.account_id, e.holders, "pairing")
            raise NumberRegisteredElsewhere(e.holders) from None
        raise DeviceBlocked("device_blocked")  # pragma: no cover (three lost races in a row)

    def status(self, account_id: str, pairing_id: str) -> Optional[dict[str, Any]]:
        """The pairing panel's status poll (Task 50): ``{pairing_id, status: pending|used|expired, ...}`` for a code
        of ``account_id``; None for anything else (unknown, or another account's code). Never the code or the token."""
        if not isinstance(pairing_id, str) or not 1 <= len(pairing_id) <= 64:
            return None
        pt = self._r.pairing.get(pairing_id)
        if pt is None or pt.account_id != account_id:
            return None
        out: dict[str, Any] = {"pairing_id": pt.id}
        if pt.used:
            out["status"] = "used"
            # Task 39: the outcome is stored on the token in the registration's own transaction, so any worker process
            # (or a restarted server) names the device; its CURRENT name comes from the device row
            dev = self._r.devices.get(pt.device_id) if pt.device_id else None
            if dev is not None and dev.account_id == account_id:
                out.update(device_id=dev.id, name=dev.name, repaired=bool(pt.repaired))
        elif pt.expires_ts <= int(self._now()):
            out["status"] = "expired"
        else:
            out.update(status="pending", expires=pt.expires_ts)
        return out

    def _paired(self, reg: Registration) -> Registration:
        """After the registration committed: tell the account's open pages (device.paired: ids, name, repaired only)."""
        if self.live is not None:
            self.live.pairing_done(reg.pairing_id)
            self._publish(reg.account_id, "device.paired", {"device_id": reg.device_id, "name": reg.name,
                                                            "repaired": reg.repaired, "pairing_id": reg.pairing_id},
                          reg.device_id)
        return reg

    def _sim_rows(self, device_id: str, sims, default: Optional[int], limits=None) -> list[Sim]:
        aad = device_id.encode()
        limits = limits or {}
        from .loginindex import sim_login_bidx
        return [Sim(device_id=device_id, subscription_id=sid,
                    number_enc=self._crypto.encrypt(num.encode(), aad) if num else None,
                    label=label, is_default=(sid == default), mms_max_bytes=limits.get(sid),
                    login_bidx=sim_login_bidx(self._crypto, num, self.region))
                for sid, num, label in sims]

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
