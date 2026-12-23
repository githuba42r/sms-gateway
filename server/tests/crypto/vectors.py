"""Fixed cross-language test vectors for the doorbell. Run as a script to regenerate."""
import base64
import json
import pathlib

from smsgw.crypto.doorbell import seal_doorbell

VECTORS_PATH = pathlib.Path(__file__).resolve().parents[3] / "docs" / "test-vectors.json"
PUSH_KEY = bytes(range(32))
PUSH_ID = "push-0001"
PAYLOAD = {"v": 1, "type": "send", "server_url": "https://sms.example.com",
           "push_id": PUSH_ID, "challenge_key": "chal-abc123"}


def build() -> dict:
    msg = seal_doorbell(PUSH_KEY, PUSH_ID, PAYLOAD)
    return {"doorbell": [{
        "push_key_b64": base64.b64encode(PUSH_KEY).decode(),
        "push_id": PUSH_ID,
        "payload": PAYLOAD,
        "expected": msg,
        "notes": "iv=HMAC-SHA256(push_key,push_id)[:12]; plaintext=2-byte BE length||compact sorted-key JSON||zero pad to 512; AES-256-GCM, no AAD; p=b64(ct||tag)",
    }]}


if __name__ == "__main__":
    VECTORS_PATH.parent.mkdir(exist_ok=True)
    VECTORS_PATH.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
