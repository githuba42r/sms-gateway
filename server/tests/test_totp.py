import re

import pytest

from smsgw import totp

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"   # base32 of ASCII "12345678901234567890" (RFC 6238 SHA-1 seed)

# RFC 6238 appendix B, SHA-1 column (8 digits). The 6-digit code is the last 6 digits.
VECTORS = [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
           (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")]


@pytest.mark.parametrize("t,code8", VECTORS)
def test_totp_rfc6238_vectors(t, code8):
    assert totp.code_at(RFC_SECRET, t, digits=8) == code8
    assert totp.code_at(RFC_SECRET, t) == code8[-6:]
    assert totp.verify(RFC_SECRET, code8[-6:], t) == t // 30


def test_totp_rejects_replay_and_old_step():
    t = 1_000_000_000
    code = totp.code_at(RFC_SECRET, t)
    step = totp.verify(RFC_SECRET, code, t)
    assert step == t // 30
    assert totp.verify(RFC_SECRET, code, t, last_step=step) is None           # replay
    assert totp.verify(RFC_SECRET, code, t + 30, last_step=step) is None      # still inside the window
    older = totp.code_at(RFC_SECRET, t - 30)
    assert totp.verify(RFC_SECRET, older, t, last_step=step) is None          # older than last accepted
    newer = totp.code_at(RFC_SECRET, t + 30)
    assert totp.verify(RFC_SECRET, newer, t, last_step=step) == step + 1      # later step is fine


def test_totp_window_boundaries():
    t = 1_000_000_005
    for off, ok in ((-90, False), (-60, False), (-30, True), (0, True), (30, True), (60, False), (90, False)):
        got = totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, t + off), t)
        assert (got is not None) is ok, off
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, t + 60), t, window=2) is not None
    assert totp.verify(RFC_SECRET, totp.code_at(RFC_SECRET, t + 30), t, window=0) is None


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "١٢٣٤٥٦", None, 123456])
def test_totp_rejects_malformed_codes(bad):
    assert totp.verify(RFC_SECRET, bad, 59) is None


def test_secret_and_uri():
    s = totp.generate_secret()
    assert re.fullmatch(r"[A-Z2-7]{32}", s) and s != totp.generate_secret()
    uri = totp.provisioning_uri("al ice", s, "SMS Gateway")
    assert uri.startswith("otpauth://totp/SMS%20Gateway%3Aal%20ice?secret=" + s)
    assert "issuer=SMS%20Gateway" in uri and "digits=6" in uri and "period=30" in uri


def test_recovery_codes_format_and_hashing():
    codes = totp.new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    for c in codes:
        assert re.fullmatch(r"[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{5}-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{5}", c)
    hs = [totp.hash_recovery_code(c, 1000) for c in codes]
    assert len(set(hs)) == 10 and all(c not in h for c, h in zip(codes, hs))
    assert totp.match_recovery_code(codes[3], hs) == 3
    assert totp.match_recovery_code(codes[3].lower().replace("-", " "), hs) == 3   # forgiving input
    assert totp.match_recovery_code("AAAAA-AAAAA", hs) is None
    assert totp.match_recovery_code("short", hs) is None
    # same code, different salt
    assert totp.hash_recovery_code(codes[0], 1000) != totp.hash_recovery_code(codes[0], 1000)
