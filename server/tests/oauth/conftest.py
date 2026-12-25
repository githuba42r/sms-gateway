"""Extension OAuth test world: the contacts World (alice with a paired phone, an admin) plus a fake browser extension holding a
P-256 key that signs requests exactly as the extension does (raw r||s, base64url), docs/superpowers/specs/2026-12-26-extension-oauth-design.md.
``Ext.code()`` mints a code the way the phone grant's ``complete`` does; the phone flow itself is in test_phone_grant.py."""
import hashlib
import json
import secrets

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from contacts.conftest import World
from smsgw.keyproof import b64url
from smsgw.oauth import PHONE_REDIRECT

# the shape of the removed browser-window flow's redirect (chromiumapp.org): never accepted at /oauth/token any more
REDIRECT = "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/"


class Ext:
    """A browser extension: its own key pair, PKCE verifier, signed requests."""

    def __init__(self, w, key=None):
        self.w = w
        self.priv = key or ec.generate_private_key(ec.SECP256R1())
        raw = self.priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.pub = b64url(raw)
        self.thumb = b64url(hashlib.sha256(raw).digest())
        self.verifier = b64url(secrets.token_bytes(64))
        self.challenge = b64url(hashlib.sha256(self.verifier.encode()).digest())
        self.state = "st-" + secrets.token_hex(8)
        self.token = None

    def sign(self, method, path, body=b"", ts=None):
        ts = str(int(self.w.clock.t) if ts is None else ts)
        msg = f"{method}|{path}|{hashlib.sha256(body).hexdigest()}|{ts}".encode()
        r, s = decode_dss_signature(self.priv.sign(msg, ec.ECDSA(hashes.SHA256())))
        return {"X-Key-Timestamp": ts, "X-Key-Signature": b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}

    def code(self, label="Chrome on Linux"):
        """A code as the phone grant issues it (tests/oauth/test_phone_grant.py drives the real phone flow end to end)."""
        acct = self.w.acct
        return self.w.ns.oauth.phone_code(acct.id, self.challenge, self.thumb, label)["code"]

    def body(self, code, **over):
        b = {"grant_type": "authorization_code", "code": code, "code_verifier": self.verifier, "redirect_uri": PHONE_REDIRECT,
             "client_id": "smsgw-extension", "public_key": self.pub}
        b.update(over)
        return json.dumps({k: v for k, v in b.items() if v is not None}).encode()

    def redeem(self, code, headers=None, signer=None, ts=None, client=None, **over):
        raw = self.body(code, **over)
        h = {"Content-Type": "application/json"}
        h.update((signer or self).sign("POST", "/oauth/token", raw, ts) if headers is None else headers)
        return (client or self.w.app.test_client()).post("/oauth/token", data=raw, headers=h)

    def register(self):
        r = self.redeem(self.code())
        assert r.status_code == 200, r.json
        self.token = r.json["access_token"]
        self.token_id = r.json["token_id"]
        return r

    def call(self, method, path, payload=None, proof=True, extra=None, ts=None, client=None, **kw):
        body = b"" if payload is None else json.dumps(payload).encode()
        h = {"Authorization": "Bearer " + self.token}
        if payload is not None:
            h["Content-Type"] = "application/json"
        if proof:
            h.update(self.sign(method, path, body, ts))
        h.update(extra or {})
        return (client or self.w.app.test_client()).open(path, method=method, data=body, headers=h, **kw)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


@pytest.fixture
def ext(w):
    return Ext(w)
