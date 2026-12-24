"""Doorbell test vectors for the `contacts` type (Task 41). Kept apart from docs/test-vectors.json so Android tests
that iterate that file are unaffected until the app learns the type. Run as a script to regenerate."""
import base64
import json
import pathlib

from smsgw.crypto.doorbell import seal_doorbell

VECTORS_PATH = pathlib.Path(__file__).resolve().parents[3] / "docs" / "test-vectors-contacts.json"
PUSH_KEY = bytes(range(32))
PUSH_ID = "contacts-0001"
PAYLOAD = {"v": 1, "type": "contacts", "server_url": "https://sms.example.com",
           "push_id": PUSH_ID, "challenge_key": "chal-abc123"}


def build() -> dict:
    msg = seal_doorbell(PUSH_KEY, PUSH_ID, PAYLOAD)
    return {"doorbell": [{
        "push_key_b64": base64.b64encode(PUSH_KEY).decode(),
        "push_id": PUSH_ID,
        "payload": PAYLOAD,
        "expected": msg,
        "notes": "same sealing as docs/test-vectors.json; type=contacts asks the phone to upload its contacts snapshot",
    }]}


if __name__ == "__main__":
    VECTORS_PATH.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
