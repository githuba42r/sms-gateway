"""Extension OAuth test world: the contacts World (alice with a paired phone, an admin) plus a fake browser extension holding a
P-256 key that signs requests exactly as the extension does (raw r||s, base64url), docs/superpowers/specs/2026-12-26-extension-oauth-design.md."""
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from contacts.conftest import World
from smsgw.keyproof import b64url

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

    def params(self, **over):
        p = {"response_type": "code", "client_id": "smsgw-extension", "redirect_uri": REDIRECT, "state": self.state,
             "code_challenge": self.challenge, "code_challenge_method": "S256", "key_thumbprint": self.thumb,
             "label": "Chrome on Linux"}
        p.update(over)
        return {k: v for k, v in p.items() if v is not None}

    def authorize_url(self, **over):
        return "/oauth/authorize?" + urlencode(self.params(**over))

    def consent(self, client=None, **over):
        r = (client or self.w.client).get(self.authorize_url(**over))
        assert r.status_code == 200, (r.status_code, r.headers.get("Location"))
        html = r.get_data(as_text=True)
        sealed = re.search(r'name="request" value="([^"]+)"', html).group(1)
        csrf = re.search(r'name="csrf_token" value="([^"]*)"', html).group(1)
        return sealed, csrf

    def decide(self, decision="allow", client=None, **over):
        sealed, csrf = self.consent(client, **over)
        return (client or self.w.client).post("/oauth/authorize",
                                              data={"request": sealed, "csrf_token": csrf, "decision": decision})

    def code(self, client=None, **over):
        r = self.decide("allow", client, **over)
        assert r.status_code == 302, r.get_data(as_text=True)
        q = parse_qs(urlsplit(r.headers["Location"]).query)
        assert q["state"] == [over.get("state", self.state)]
        return q["code"][0]

    def body(self, code, **over):
        b = {"grant_type": "authorization_code", "code": code, "code_verifier": self.verifier, "redirect_uri": REDIRECT,
             "client_id": "smsgw-extension", "public_key": self.pub}
        b.update(over)
        return json.dumps({k: v for k, v in b.items() if v is not None}).encode()

    def redeem(self, code, headers=None, signer=None, ts=None, client=None, **over):
        raw = self.body(code, **over)
        h = {"Content-Type": "application/json"}
        h.update((signer or self).sign("POST", "/oauth/token", raw, ts) if headers is None else headers)
        return (client or self.w.app.test_client()).post("/oauth/token", data=raw, headers=h)

    def register(self, client=None):
        r = self.redeem(self.code(client))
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
