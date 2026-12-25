"""Contract vectors for phone sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §9): the sealed ``auth`` and
``auth_resolved`` doorbells (built by the real DoorbellService), a decision body and its exact device-signed string with a fixed
P-256 key and a deterministic (RFC 6979) signature, identifier normalisation, the login lookup index, and sample API bodies.
Kept apart from the other vector files. Run as a script to regenerate:
    python tests/crypto/vectors_phone_auth.py"""
import base64
import hashlib
import json
import pathlib
from types import SimpleNamespace

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from smsgw.crypto.envelope import EnvelopeCrypto, login_bidx_key
from smsgw.db.repos import Account, Device
from smsgw.doorbell import DoorbellService, derive_challenge_key
from smsgw.events import NullEventSink
from smsgw.fcm import FcmResult
from smsgw.phone import normalise_number

VECTORS_PATH = pathlib.Path(__file__).resolve().parents[3] / "docs" / "test-vectors-phone-auth.json"
PUSH_KEY = bytes(range(32))
MASTER = bytes(range(32, 64))
SERVER_URL = "https://sms.example.com"
ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
DEVICE_ID = "fedcba9876543210fedcba9876543210"
RID = "R2xvd2luZ1JlcXVlc3QwMQ"                         # 22 base64url (16 random bytes in production)
STATE = "U3RhdGVGb3JEZXZpY2UwMQ"                       # 22 base64url, single use, per request and device
PUSH_ID_AUTH = "auth-0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e"     # production: f"auth-{uuid4().hex}", fresh per ring
PUSH_ID_RESOLVED = "auth-resolved-5e4d3c2b1a0f9e8d7c6b5a4f3e2d1c0b"
TS = 1767225600                                        # request time (epoch seconds)
NUMBER = 47
MOBILE = "+61412345678"
DECIDED_TS = TS + 20
# a fixed P-256 test key (NEVER a real device's): private scalar = SHA-256("smsgw phone-auth vector key")
PRIV = ec.derive_private_key(int.from_bytes(hashlib.sha256(b"smsgw phone-auth vector key").digest(), "big"), ec.SECP256R1())


def _seal(type_, push_id, extra):
    sent = []

    class Client:
        def send(self, token, data):
            sent.append(data)
            return FcmResult("ok")

    crypto = EnvelopeCrypto(MASTER)
    repos = SimpleNamespace(accounts=SimpleNamespace(get=lambda _id: Account(id=ACCOUNT_ID, username="a", status="active")))
    dev = Device(id=DEVICE_ID, account_id=ACCOUNT_ID, name="p", fcm_token="T" * 20,
                 push_key_enc=crypto.encrypt(PUSH_KEY, DEVICE_ID.encode()))
    bell = DoorbellService(repos, crypto, SimpleNamespace(get=lambda: Client()), SimpleNamespace(public_url=SERVER_URL),
                           NullEventSink(), now=lambda: TS)
    assert bell.ring(dev, type_, push_id, extra=extra).status == "ok"
    return sent[0]


def decision_body() -> str:
    return json.dumps({"account_id": ACCOUNT_ID, "chosen_number": NUMBER, "decided_ts": DECIDED_TS, "decision": "approve",
                       "mobile": MOBILE, "state": STATE, "uv": True}, separators=(",", ":"), sort_keys=True)


def _compact(o) -> str:
    return json.dumps(o, separators=(",", ":"), sort_keys=True)


# ---- the shared wire contract (replayed by tests/phoneauth/test_contract.py against the real app; asserted by the Android
# AuthContractTest (request builders and parsers) and by extension/tests/contract.test.js (fetch shaping and parsing)) ----
C_POLL = "UG9sbFNlY3JldEJhc2U2NHVybDQzY2hhcmFjdGVyc0E"     # 43 base64url (32 random bytes in production)
C_SIM = "+61400000009"                                   # the paired phone's default SIM: `m` of an email sign-in
C_IP = "203.0.113.7"
C_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
C_LABEL = "Firefox on Linux"
C_WRONG = 12


def _decision(decision, number, uv, ts, state=STATE, reason=None) -> str:
    b = {"account_id": ACCOUNT_ID, "chosen_number": number, "decided_ts": ts, "decision": decision, "mobile": C_SIM,
         "state": state, "uv": uv}
    if reason is not None:
        b["reason"] = reason
    return _compact(b)


def contract() -> dict:
    p = f"/api/v1/auth/phone/{RID}"
    pub = {"Content-Type": "application/json", "X-Login-Secret": C_POLL}
    view = {"account_id": ACCOUNT_ID, "client": "extension", "exp": TS + 120, "label": C_LABEL, "m": C_SIM, "n": NUMBER,
            "request_id": RID, "requester": {"ip": C_IP, "ua": C_LABEL}, "server": SERVER_URL, "st": STATE,
            "status": "pending", "ts": TS}
    dpath = f"/api/v1/device/auth/{RID}/decision"
    return {
        "about": ("Exact wire shapes of phone sign-in (spec §3.1, §3.2). The server test pins the random request id, poll "
                  "secret, number and state to `fixed`, sets the clock to `now` (+ the offsets given) and replaces "
                  "`account_id` with the real account id; everything else is compared byte for byte / by JSON equality. "
                  "Android builds the `device.decision.*.body` strings from `device.view.response.body` and parses the "
                  "views and answers; the extension shapes the `start`/`status`/`resend`/`cancel`/`complete`/"
                  "`email_recovery`/`revoke_current` requests and parses their answers. A suspended account (3 refusals "
                  "in an hour) is answered exactly like a phantom: start 200, status pending until it expires; there is "
                  "no `suspended` status."),
        "now": TS,
        "server": SERVER_URL,
        "account_id": ACCOUNT_ID,
        "fixed": {"request_id": RID, "poll_secret": C_POLL, "number": NUMBER, "state": STATE, "mobile": C_SIM,
                  "requester_ip": C_IP, "user_agent": C_UA},
        "methods": {"request": {"method": "GET", "path": "/api/v1/auth/methods"},
                    "response": {"status": 200, "body": {"google": False, "password": True, "phone": True}},
                    "disabled": {"status": 200, "body": {"google": False, "password": True, "phone": False}}},
        "start": {"request": {"method": "POST", "path": "/api/v1/auth/phone/start", "headers": {"Content-Type": "application/json"},
                              "body": {"client": "extension", "identifier": "alice@example.com", "label": C_LABEL}},
                  "response": {"status": 200, "body": {"expires_in": 120, "number_to_match": NUMBER, "poll_interval_ms": 2000,
                                                       "poll_secret": C_POLL, "request_id": RID}},
                  "disabled": {"status": 404, "body": {"error": "phone_signin_disabled"}},
                  "invalid_identifier": {"body": {"client": "extension", "identifier": "nobody", "label": C_LABEL},
                                         "response": {"status": 422, "body": {"error": "invalid_identifier"}}}},
        "status": {"request": {"method": "GET", "path": f"{p}/status", "headers": {"X-Login-Secret": C_POLL}},
                   "statuses": ["pending", "approved", "awaiting_code", "denied", "expired", "cancelled", "superseded",
                                "completed"],
                   "responses": {
                       "pending": {"at": 0, "status": 200, "body": {"expires_in": 120, "resend_in": 30, "status": "pending"}},
                       "approved": {"at": 20, "status": 200, "body": {"expires_in": 60, "resend_in": 0, "status": "approved"}},
                       "awaiting_code": {"at": 20, "status": 200,
                                         "body": {"expires_in": 300, "resend_in": 0, "status": "awaiting_code"}},
                       "denied": {"status": 200, "body": {"expires_in": 0, "resend_in": 0, "status": "denied"}},
                       "expired": {"at": 120, "status": 200, "body": {"expires_in": 0, "resend_in": 0, "status": "expired"}},
                       "cancelled": {"status": 200, "body": {"expires_in": 0, "resend_in": 0, "status": "cancelled"}},
                       "superseded": {"status": 200, "body": {"expires_in": 0, "resend_in": 0, "status": "superseded"}},
                       "completed": {"status": 200, "body": {"expires_in": 0, "resend_in": 0, "status": "completed"}},
                       "wrong_secret": {"status": 404, "body": {"error": "not_found"}}}},
        "resend": {"request": {"method": "POST", "path": f"{p}/resend", "headers": pub, "body": {}},
                   "too_early": {"at": 0, "status": 429, "body": {"error": "rate_limited"}, "retry_after": "30"},
                   "ok": {"at": 30, "status": 200, "body": {"resend_in": 30}}},
        "cancel": {"request": {"method": "POST", "path": f"{p}/cancel", "headers": pub, "body": {}},
                   "response": {"status": 200, "body": {"ok": True}}},
        "complete": {"request": {"method": "POST", "path": f"{p}/complete", "headers": pub},
                     "bodies": {"first": {}, "replaces": {"replaces_token": "<the stored token>"},
                                "code": {"code": "<6 digits>"}, "recovery": {"recovery_code": "<recovery code>"}},
                     "token": {"status": 200, "keys": ["label", "scopes", "token", "token_id"], "scopes": ["read", "send"],
                               "label": f"Browser extension ({C_LABEL})", "token_prefix": "smsgw_"},
                     "totp": {"status": 200, "keys": ["challenge", "email_recovery", "totp_required"],
                              "totp_required": True, "email_recovery": False},
                     "wrong_code": {"status": 401, "body": {"error": "invalid credentials"}},
                     "not_approved": {"status": 409, "body": {"error": "not_approved"}},
                     "expired": {"status": 410, "body": {"error": "expired"}}},
        "email_recovery": {"request": {"method": "POST", "path": "/api/v1/auth/login/totp/email-recovery",
                                       "headers": {"Content-Type": "application/json"}, "body_keys": ["challenge"]},
                           "response": {"status": 202, "keys": ["message", "ok"]}},
        "revoke_current": {"request": {"method": "DELETE", "path": "/api/v1/tokens/current",
                                       "headers": {"Authorization": "Bearer <token>"}},
                           "response": {"status": 200, "body": {"ok": True}}, "again": {"status": 401}},
        "device": {
            "pending": {"request": {"method": "GET", "path": "/api/v1/device/auth/pending"},
                        "response": {"status": 200, "body": {"requests": [view]}},
                        "disabled": {"status": 200, "body": {"requests": []}}},
            "view": {"request": {"method": "GET", "path": f"/api/v1/device/auth/{RID}"},
                     "response": {"status": 200, "body": view},
                     "decided": {"status": 200, "status_value": "approved", "st": None},
                     "disabled": {"status": 404, "body": {"error": "not_found"}}},
            "decision": {
                "path": dpath,
                "approve": {"at": 20, "choice": {"decision": "approve", "chosen_number": NUMBER, "uv": True},
                            "body": _decision("approve", NUMBER, True, TS + 20),
                            "response": {"status": 200, "body": {"status": "approved"}}},
                "approve_no_uv": {"at": 20, "choice": {"decision": "approve", "chosen_number": NUMBER, "uv": False},
                                  "body": _decision("approve", NUMBER, False, TS + 20),
                                  "response": {"status": 200, "body": {"status": "approved"}}},
                "wrong_number": {"at": 20, "choice": {"decision": "approve", "chosen_number": C_WRONG, "uv": True},
                                 "body": _decision("approve", C_WRONG, True, TS + 20),
                                 "response": {"status": 200, "body": {"status": "denied"}}},
                "deny_declined": {"at": 20, "choice": {"decision": "deny", "reason": "declined"},
                                  "body": _decision("deny", None, False, TS + 20, reason="declined"),
                                  "response": {"status": 200, "body": {"status": "denied"}}},
                "deny_not_me": {"at": 20, "choice": {"decision": "deny", "reason": "not_me"},
                                "body": _decision("deny", None, False, TS + 20, reason="not_me"),
                                "response": {"status": 200, "body": {"status": "denied"}}},
                "replay": {"status": 409, "body": {"error": "already_decided"}},
                "expired": {"at": 120, "body": _decision("approve", NUMBER, True, TS + 120),
                            "response": {"status": 409, "body": {"error": "expired"}}},
                "bad_state": {"at": 20, "body": _decision("approve", NUMBER, True, TS + 20, state="A" * 22),
                              "response": {"status": 422, "body": {"error": "bad_state"}}},
                "malformed": {"at": 20, "body": _compact({"decision": "approve"}),
                              "response": {"status": 422, "body": {"error": "bad_decision"}}},
                "disabled": {"status": 404, "body": {"error": "not_found"}},
            },
        },
    }


def build() -> dict:
    auth_fields = {"rid": RID, "ts": TS, "aid": ACCOUNT_ID, "n": NUMBER, "st": STATE, "exp": TS + 120, "m": MOBILE}
    auth_plain = {"v": 1, "type": "auth", "server_url": SERVER_URL, "push_id": PUSH_ID_AUTH,
                  "challenge_key": derive_challenge_key(PUSH_KEY, PUSH_ID_AUTH), **auth_fields}
    res_plain = {"v": 1, "type": "auth_resolved", "server_url": SERVER_URL, "push_id": PUSH_ID_RESOLVED,
                 "challenge_key": derive_challenge_key(PUSH_KEY, PUSH_ID_RESOLVED), "rid": RID}
    body = decision_body()
    path = f"/api/v1/device/auth/{RID}/decision"
    body_sha = hashlib.sha256(body.encode()).hexdigest()
    signed = f"POST|{path}|{body_sha}|{DECIDED_TS}"
    sig = PRIV.sign(signed.encode(), ec.ECDSA(hashes.SHA256(), deterministic_signing=True))
    pem = PRIV.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    key = login_bidx_key(MASTER)
    return {
        "notes": ("Phone sign-in contract. Doorbells: same sealing as docs/test-vectors.json (512-byte padded plaintext, "
                  "IV = HMAC-SHA256(push_key, push_id)[:12], AES-256-GCM); plaintext JSON has sorted keys, compact separators. "
                  "push_id is fresh per ring; challenge_key = base64(HMAC-SHA256(push_key, 'smsgw/doorbell/challenge_key/v1\\0' "
                  "|| push_id)[:16]) (the Task 66 helper). Decision: the standard device signature over "
                  "METHOD|PATH|SHA256_HEX(body)|TIMESTAMP with the device key; the vector signature is deterministic "
                  "(RFC 6979) so the file is reproducible, the app's randomised ECDSA signatures verify the same way."),
        "doorbell": [
            {"push_key_b64": base64.b64encode(PUSH_KEY).decode(), "push_id": PUSH_ID_AUTH, "payload": auth_plain,
             "expected": _seal("auth", PUSH_ID_AUTH, auth_fields)},
            {"push_key_b64": base64.b64encode(PUSH_KEY).decode(), "push_id": PUSH_ID_RESOLVED, "payload": res_plain,
             "expected": _seal("auth_resolved", PUSH_ID_RESOLVED, {"rid": RID})},
        ],
        "decision": {
            "path": path, "body": body, "body_sha256_hex": body_sha, "timestamp": str(DECIDED_TS),
            "signed_string": signed, "device_public_key_pem": pem,
            "signature_b64": base64.b64encode(sig).decode(),
            "headers": {"Authorization": "Bearer <device_auth>", "X-Device-Timestamp": str(DECIDED_TS),
                        "X-Device-Signature": base64.b64encode(sig).decode(), "Content-Type": "application/json"},
            # the ring's `m` is echoed in every decision, a deny included (§3.2 step 4 compares it before the decision is read)
            "deny_example_body": json.dumps({"account_id": ACCOUNT_ID, "chosen_number": None, "decided_ts": DECIDED_TS,
                                             "decision": "deny", "mobile": MOBILE, "reason": "not_me", "state": STATE,
                                             "uv": False}, separators=(",", ":"), sort_keys=True),
        },
        "contract": contract(),
        "identifier": [
            {"input": "0412 345 678", "default_region": "AU", "e164": normalise_number("0412 345 678", "AU")},
            {"input": "+61 412 345 678", "default_region": "AU", "e164": normalise_number("+61 412 345 678", "AU")},
            {"input": "(04) 1234 5678", "default_region": "AU", "e164": normalise_number("(04) 1234 5678", "AU")},
        ],
        "login_bidx": {
            "master_key_b64": base64.b64encode(MASTER).decode(), "hkdf_info": "smsgw|login-bidx",
            "derived_key_hex": key.hex(), "value": MOBILE,
            "bidx_hex": EnvelopeCrypto(MASTER).login_bidx(MOBILE),
            "notes": "key = HKDF-SHA256(ikm=master_key, salt=none, info='smsgw|login-bidx', L=32); bidx = HMAC-SHA256(key, e164) hex",
        },
        "samples": {
            "start_request": {"identifier": "alice@example.com", "client": "extension", "label": "Firefox on Linux"},
            "start_response": {"request_id": RID, "number_to_match": NUMBER, "expires_in": 120,
                               "poll_secret": "UG9sbFNlY3JldEJhc2U2NHVybDQzY2hhcmFjdGVyc0E", "poll_interval_ms": 2000},
            "status_response": {"status": "pending", "expires_in": 107, "resend_in": 17},
            "device_view": {"request_id": RID, "status": "pending", "client": "extension", "label": "Firefox on Linux",
                            "requester": {"ip": "203.0.113.7", "ua": "Firefox on Linux"}, "ts": TS, "exp": TS + 120,
                            "account_id": ACCOUNT_ID, "n": NUMBER, "st": STATE, "m": MOBILE, "server": SERVER_URL},
            "decision_response": {"status": "approved"},
            "complete_web_response": {"account": {"id": ACCOUNT_ID, "username": "alice", "role": "user", "status": "active",
                                                  "created_ts": 1000}, "csrf_token": "<csrf>"},
            "complete_extension_response": {"token": "smsgw_<shown once>", "token_id": "<id>", "scopes": ["read", "send"],
                                            "label": "Browser extension (Firefox on Linux)"},
            "complete_totp_response": {"totp_required": True, "email_recovery": False, "challenge": "<half-login challenge>"},
        },
    }


if __name__ == "__main__":
    VECTORS_PATH.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
