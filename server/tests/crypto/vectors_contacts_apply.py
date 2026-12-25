"""Test vectors for the `contacts_apply` doorbell and the contact-change protocol (Task 58). Kept apart from the other
vector files so existing Android tests are unaffected. Run as a script to regenerate docs/test-vectors-contacts-apply.json."""
import base64
import json
import pathlib

from smsgw.crypto.doorbell import seal_doorbell

VECTORS_PATH = pathlib.Path(__file__).resolve().parents[3] / "docs" / "test-vectors-contacts-apply.json"
PUSH_KEY = bytes(range(32))
PUSH_ID = "contacts-apply-0001"
PAYLOAD = {"v": 1, "type": "contacts_apply", "server_url": "https://sms.example.com",
           "push_id": PUSH_ID, "challenge_key": "chal-abc123"}

# GET /api/v1/device/contacts/changes (signed device request) answers like this (ids and times are examples)
CHANGES_RESPONSE = {
    "changes": [
        {"id": "5d1f0c7e9a3b4c2d8e6f1a0b9c8d7e6f", "seq": 1, "op": "add", "key": None,
         "client_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90", "created_ts": 1760000000,
         "name": "Neil New", "numbers": [{"number": "+61412345678", "label": "mobile"}], "notes": "met at the fair"},
        {"id": "6e2a1d8f0b4c5d3e9f7a2b1c0d9e8f70", "seq": 2, "op": "update", "key": "lookup-key-17", "client_id": None,
         "created_ts": 1760000100,
         "name": "Anna Smith", "numbers": [{"number": "+61412345671", "label": "work"}], "notes": ""},
        {"id": "7f3b2e9a1c5d6e4f0a8b3c2d1e0f9a81", "seq": 3, "op": "delete", "key": "lookup-key-23", "client_id": None,
         "created_ts": 1760000200},
    ],
    "next_cursor": None, "server_time": 1760000300,
}
# POST /api/v1/device/contacts/changes/result
RESULT_REQUEST = {"results": [
    {"id": "5d1f0c7e9a3b4c2d8e6f1a0b9c8d7e6f", "state": "applied", "new_lookup_key": "lookup-key-90"},
    {"id": "6e2a1d8f0b4c5d3e9f7a2b1c0d9e8f70", "state": "applied"},
    {"id": "7f3b2e9a1c5d6e4f0a8b3c2d1e0f9a81", "state": "rejected", "reason": "no_permission"},
]}
RESULT_RESPONSE = {"ok": True, "recorded": 3, "unknown": []}


def build() -> dict:
    return {
        "doorbell": [{
            "push_key_b64": base64.b64encode(PUSH_KEY).decode(), "push_id": PUSH_ID, "payload": PAYLOAD,
            "expected": seal_doorbell(PUSH_KEY, PUSH_ID, PAYLOAD),
            "notes": "same sealing as docs/test-vectors.json; type=contacts_apply asks the phone to fetch and apply pending contact changes",
        }],
        "changes_response": CHANGES_RESPONSE, "result_request": RESULT_REQUEST, "result_response": RESULT_RESPONSE,
    }


if __name__ == "__main__":
    VECTORS_PATH.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
