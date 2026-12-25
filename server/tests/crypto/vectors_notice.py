"""Doorbell test vectors for the `notice` type (Task 74b: someone tried to register this phone's number on another account).
Kept apart from the other vector files so Android tests that iterate those are unaffected. The sealed message is produced by the
real server path (``DoorbellService.ring`` with a recording FCM client), so the file is what a phone really receives. Run as a
script to regenerate."""
import base64
import json
import pathlib

VECTORS_PATH = pathlib.Path(__file__).resolve().parents[3] / "docs" / "test-vectors-notice.json"
PUSH_KEY = bytes(range(32))
MASTER = bytes(range(32, 64))
PUSH_ID = "notice-" + "0123456789abcdef" * 2          # the server's form: notice-<uuid4 hex>
SERVER_URL = "https://sms.example.com"
TS = 1767225600


def ring() -> dict:
    """Seals one notice exactly as the server does and returns the FCM data map."""
    from smsgw.crypto.envelope import EnvelopeCrypto
    from smsgw.db.repos import Account, Device
    from smsgw.doorbell import DoorbellService
    from smsgw.events import NullEventSink
    from smsgw.fcm import FcmResult

    crypto = EnvelopeCrypto(MASTER)
    dev = Device(id="dev-notice", account_id="acct", name="p", fcm_token="FT",
                 push_key_enc=crypto.encrypt(PUSH_KEY, b"dev-notice"))
    sent = []

    class Client:
        def send(self, token, data):
            sent.append(dict(data))
            return FcmResult("ok")

    class Provider:
        def get(self):
            return Client()

    class Accounts:
        def get(self, _id):
            return Account(id="acct", username="u", status="active")

    class Repos:
        accounts = Accounts()

    class Settings:
        public_url = SERVER_URL

    DoorbellService(Repos(), crypto, Provider(), Settings(), NullEventSink(), now=lambda: TS).ring(
        dev, "notice", PUSH_ID, extra={"kind": "number_conflict", "ts": TS})
    return sent[0]


def build() -> dict:
    from smsgw.crypto.doorbell import open_doorbell
    msg = ring()
    return {"doorbell": [{
        "push_key_b64": base64.b64encode(PUSH_KEY).decode(),
        "push_id": PUSH_ID,
        "payload": open_doorbell(PUSH_KEY, msg),
        "expected": msg,
        "notes": "same sealing as docs/test-vectors.json; type=notice kind=number_conflict: someone on the server tried to "
                 "register this phone's number (or this phone) on another account. No data about the other account.",
    }]}


if __name__ == "__main__":
    VECTORS_PATH.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
