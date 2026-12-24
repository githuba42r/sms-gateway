"""RFC 6238 TOTP (SHA-1, 6 digits, 30 s) and single-use recovery codes. Pure functions, no I/O."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from typing import Optional
from urllib.parse import quote

PERIOD_S = 30
DIGITS = 6
SECRET_BYTES = 20            # 160 bits
RECOVERY_COUNT = 10
RECOVERY_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"   # no 0 O 1 I L
RECOVERY_HALF = 5            # xxxxx-xxxxx
RECOVERY_ITERATIONS = 100_000


def generate_secret() -> str:
    """160-bit random secret, base32 without padding (32 chars)."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode().rstrip("=")


def _key(secret_b32: str) -> bytes:
    s = secret_b32.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(key: bytes, counter: int, digits: int = DIGITS) -> str:
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(n).zfill(digits)


def step_for(t: float) -> int:
    return int(t // PERIOD_S)


def code_at(secret_b32: str, t: float, digits: int = DIGITS) -> str:
    return hotp(_key(secret_b32), step_for(t), digits)


def provisioning_uri(account: str, secret: str, issuer: str) -> str:
    label = quote(f"{issuer}:{account}", safe="")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer, safe='')}"
            f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD_S}")


def verify(secret: str, code: str, now: float, window: int = 1, *,
           last_step: Optional[int] = None) -> Optional[int]:
    """Matched time step, or None. Steps <= ``last_step`` are rejected (no replay)."""
    if not isinstance(code, str):
        return None
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isascii() or not code.isdigit():
        return None
    try:
        key = _key(secret)
    except Exception:  # noqa: BLE001
        return None
    cur, found = step_for(now), None
    for step in range(cur - window, cur + window + 1):       # always scan every step (constant work)
        if hmac.compare_digest(hotp(key, step), code) and found is None:
            found = step
    if found is None or (last_step is not None and found <= last_step):
        return None
    return found


# ---- recovery codes ----
def new_recovery_codes(count: int = RECOVERY_COUNT) -> list[str]:
    def one() -> str:
        a = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_HALF * 2))
        return a[:RECOVERY_HALF] + "-" + a[RECOVERY_HALF:]
    return [one() for _ in range(count)]


def normalize_recovery(code: str) -> str:
    return "".join(ch for ch in str(code).upper() if ch not in " -\t")


def hash_recovery_code(code: str, iterations: int = RECOVERY_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", normalize_recovery(code).encode(), salt, iterations)
    return "r1$%d$%s$%s" % (iterations, salt.hex(), dk.hex())


def match_recovery_code(code: str, hashes: list[str]) -> Optional[int]:
    """Index of the stored hash that ``code`` matches. Checks every entry (no early exit)."""
    norm = normalize_recovery(code)
    if len(norm) != RECOVERY_HALF * 2 or any(c not in RECOVERY_ALPHABET for c in norm):
        return None
    found = None
    for i, h in enumerate(hashes):
        try:
            tag, iters, salt, want = h.split("$")
            dk = hashlib.pbkdf2_hmac("sha256", norm.encode(), bytes.fromhex(salt), int(iters))
            ok = tag == "r1" and hmac.compare_digest(dk.hex(), want)
        except ValueError:
            continue
        if ok and found is None:
            found = i
    return found
