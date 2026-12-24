import base64
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from flask import Flask, g, jsonify

from smsgw.api.admin import Services, make_admin_blueprint
from smsgw.api.v1_device import make_device_blueprint
from smsgw.crypto.signing import ServerKey
from smsgw.deviceauth import require_device
from smsgw.pairing import CODE_ALPHABET

from .test_admin_api import PW, csrf, login, setup_admin


@pytest.fixture(scope="session")
def server_key(tmp_path_factory):
    return ServerKey.load_or_create(tmp_path_factory.mktemp("k") / "server.pem")


@pytest.fixture
def services(make_services, settings, server_key):
    return make_services(settings, server_key=server_key)


@pytest.fixture
def app(services, clock):
    app = Flask(__name__)
    app.register_blueprint(make_admin_blueprint(services))
    app.register_blueprint(make_device_blueprint(services))

    @app.post("/api/v1/device/ping")
    @require_device(services.device_auth, clock)
    def ping():
        return jsonify(device=g.device.id)
    return app


class Dev:
    def __init__(self, kind="ec"):
        if kind == "ec":
            self.key = ec.generate_private_key(ec.SECP256R1())
        else:
            self.key = rsa.generate_private_key(65537, 2048)
        self.kind = kind

    def sign(self, data: bytes) -> str:
        if self.kind == "ec":
            s = self.key.sign(data, ec.ECDSA(hashes.SHA256()))
        else:
            s = self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        return base64.b64encode(s).decode()

    def pem(self):
        return self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def spki_b64(self):
        return base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()


@pytest.fixture
def user(client, services):
    """A logged-in `user` account (admins may not pair devices: Task 23), with the server's admin set up."""
    from smsgw.identity import hash_password
    setup_admin(client)
    services.repos.accounts.create("member", status="active", now=1,
                                   password_hash=hash_password(PW, 1000))
    return login(client, "member")


def issue(client, user):
    r = client.post("/api/v1/devices/pair", headers={"X-CSRF-Token": user})
    assert r.status_code == 200, r.get_data()
    return r.get_json()


def reg_body(dev, proof, fcm="fcm123-00000000000000000", **kw):
    b = {"token": proof, "fcm_token": fcm, "device_pubkey": dev.pem(),
         "signature": dev.sign(f"{fcm}|{proof}".encode()), "name": "Pixel", "model": "Pixel 8",
         "sims": [{"subscription_id": 3, "number": "+61400111222", "label": "Work"},
                  {"subscription_id": 5, "number": "+61400333444", "label": "Home"}]}
    b.update(kw)
    return b


def test_register_happy_path_creates_device_and_sims(client, services, user):
    p = issue(client, user)
    dev = Dev()
    r = client.post("/api/v1/device/register", json=reg_body(dev, p["token"]))
    assert r.status_code == 201, r.get_data()
    j = r.get_json()
    d = services.repos.devices.get(j["device_id"])
    assert d.name == "Pixel" and d.fcm_token == "fcm123-00000000000000000" and d.account_id
    assert d.device_auth_hash == hashlib.sha256(j["device_auth"].encode()).hexdigest()
    assert j["device_auth"].startswith("smsgwd_")
    push = base64.b64decode(j["push_key_b64"])
    assert len(push) == 32
    aad = d.id.encode()
    assert services.crypto.decrypt(d.push_key_enc, aad) == push
    sims = {s.subscription_id: s for s in services.repos.devices.list_sims(d.id)}
    assert set(sims) == {3, 5}
    assert services.crypto.decrypt(sims[3].number_enc, aad) == b"+61400111222"
    assert b"+61400" not in sims[3].number_enc
    assert d.default_sim == 3


def test_device_auth_never_stored_in_plaintext(client, services, user):
    p = issue(client, user)
    j = client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"])).get_json()
    d = services.repos.devices.get(j["device_id"])
    assert j["device_auth"] not in repr(d)
    assert j["push_key_b64"] not in repr(d)


def test_register_with_code_rsa_and_spki_b64(client, services, user):
    p = issue(client, user)
    assert len(p["code"]) == 8 and set(p["code"]) <= set(CODE_ALPHABET)
    dev = Dev("rsa")
    body = reg_body(dev, p["code"], device_pubkey=dev.spki_b64())
    del body["token"]
    body["code"] = p["code"]
    r = client.post("/api/v1/device/register", json=body)
    assert r.status_code == 201, r.get_data()
    # code stored hashed
    assert services.repos.pairing.by_code(p["code"]) is None


def test_token_single_use(client, user):
    p = issue(client, user)
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"])).status_code == 201
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"])).status_code == 410


def test_code_and_token_are_the_same_credential(client, user):
    p = issue(client, user)
    d = Dev()
    body = reg_body(d, p["code"]); del body["token"]; body["code"] = p["code"]
    assert client.post("/api/v1/device/register", json=body).status_code == 201
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"])).status_code == 410


def test_token_expired_410(client, user, clock):
    p = issue(client, user)
    clock.t += 15 * 60 + 1
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"])).status_code == 410


def test_unknown_token_404_and_no_device(client, services, user):
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), "nope")).status_code == 404
    assert services.repos.devices.list_for_account(services.repos.accounts.by_username("root").id) == []


def test_bad_signature_400_creates_nothing_and_keeps_token(client, services, user):
    p = issue(client, user)
    good, other = Dev(), Dev()
    b = reg_body(good, p["token"], signature=other.sign(b"fcm123-00000000000000000|" + p["token"].encode()))
    assert client.post("/api/v1/device/register", json=b).status_code == 400
    b2 = reg_body(good, p["token"], fcm="different-token-0000000")
    b2["signature"] = good.sign(b"fcm123-00000000000000000|" + p["token"].encode())  # signs other fcm
    assert client.post("/api/v1/device/register", json=b2).status_code == 400
    assert services.repos.devices.list_for_account(services.repos.accounts.by_username("root").id) == []
    assert client.post("/api/v1/device/register", json=reg_body(good, p["token"])).status_code == 201


@pytest.mark.parametrize("mut", [
    {"device_pubkey": "garbage"}, {"fcm_token": ""}, {"name": None}, {"sims": "x"},
    {"sims": [{"subscription_id": "a"}]}, {"sims": [{"subscription_id": 1}, {"subscription_id": 1}]},
])
def test_invalid_bodies_400(client, services, user, mut):
    p = issue(client, user)
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"], **mut)).status_code == 400


def test_non_p256_ec_key_rejected(client, user):
    p = issue(client, user)
    k = ec.generate_private_key(ec.SECP384R1())
    pem = k.public_key().public_bytes(serialization.Encoding.PEM,
                                      serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    assert client.post("/api/v1/device/register",
                       json=reg_body(Dev(), p["token"], device_pubkey=pem)).status_code == 400


def test_pair_requires_session_and_csrf(client, services, user):
    assert client.post("/api/v1/devices/pair").status_code == 403  # session, no csrf
    anon = client.application.test_client()
    assert anon.post("/api/v1/devices/pair").status_code == 401
    tok = services.tokens.issue_token(services.repos.accounts.by_username("root").id, {"read"}, None, "t")
    assert anon.post("/api/v1/devices/pair", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_qr_payload_includes_fcm_block_only_when_configured(client, services, user, server_key):
    p = json.loads(issue(client, user)["payload_json"])
    assert "fcm" not in p
    assert p["v"] == 1 and p["server_url"] == "https://sms.example.com" and p["pk"] == server_key.public_pem()
    opts = {"projectId": "pid", "applicationId": "app", "apiKey": "key", "gcmSenderId": "123"}
    services.repos.settings.set("fcm_client_options", json.dumps({**opts, "junk": 1}))
    issued = issue(client, user)
    p = json.loads(issued["payload_json"])
    assert p["fcm"] == opts and p["token"] == issued["token"] and p["expires"] == issued["expires"]


def test_pairing_stores_only_hashes(client, services, user):
    p = issue(client, user)
    pt = services.repos.pairing.by_hash(hashlib.sha256(p["token"].encode()).hexdigest())
    assert pt is not None and p["token"] not in repr(pt) and p["code"] not in repr(pt)


# ---- DeviceAuth ----
def signed(dev, auth, now, method="POST", path="/api/v1/device/ping", body=b""):
    ts = str(int(now))
    msg = f"{method}|{path}|{hashlib.sha256(body).hexdigest()}|{ts}".encode()
    return {"Authorization": f"Bearer {auth}", "X-Device-Timestamp": ts, "X-Device-Signature": dev.sign(msg)}


@pytest.fixture
def paired(client, user):
    dev = Dev()
    j = client.post("/api/v1/device/register",
                    json=reg_body(dev, issue(client, user)["token"])).get_json()
    return dev, j


def test_deviceauth_accepts_valid_and_rejects_stale_timestamp_and_bad_signature(client, services, clock, paired):
    dev, j = paired
    a = services.device_auth
    h = signed(dev, j["device_auth"], clock.t)
    assert a.authenticate(h, "POST", "/api/v1/device/ping", b"", clock.t).id == j["device_id"]
    # stale / future beyond skew
    old = signed(dev, j["device_auth"], clock.t - 301)
    assert a.authenticate(old, "POST", "/api/v1/device/ping", b"", clock.t) is None
    fut = signed(dev, j["device_auth"], clock.t + 301)
    assert a.authenticate(fut, "POST", "/api/v1/device/ping", b"", clock.t) is None
    assert a.authenticate(signed(dev, j["device_auth"], clock.t - 299), "POST", "/api/v1/device/ping", b"", clock.t)
    # bad signatures: wrong key, tampered body/path/method
    assert a.authenticate(signed(Dev(), j["device_auth"], clock.t), "POST", "/api/v1/device/ping", b"", clock.t) is None
    assert a.authenticate(h, "POST", "/api/v1/device/ping", b"x", clock.t) is None
    assert a.authenticate(h, "POST", "/other", b"", clock.t) is None
    assert a.authenticate(h, "GET", "/api/v1/device/ping", b"", clock.t) is None
    # wrong / missing bearer, missing headers
    assert a.authenticate({**h, "Authorization": "Bearer smsgwd_wrong"}, "POST", "/api/v1/device/ping", b"", clock.t) is None
    for k in ("Authorization", "X-Device-Timestamp", "X-Device-Signature"):
        assert a.authenticate({x: v for x, v in h.items() if x != k}, "POST", "/api/v1/device/ping", b"", clock.t) is None
    assert a.authenticate({**h, "X-Device-Timestamp": "abc"}, "POST", "/api/v1/device/ping", b"", clock.t) is None


def test_deviceauth_revoked_device_rejected(client, services, clock, paired):
    dev, j = paired
    services.repos.devices.update_status(j["device_id"], "revoked")
    assert services.device_auth.authenticate(signed(dev, j["device_auth"], clock.t), "POST",
                                             "/api/v1/device/ping", b"", clock.t) is None


def test_require_device_decorator(client, clock, paired):
    dev, j = paired
    body = b'{"a":1}'
    h = signed(dev, j["device_auth"], clock.t, body=body)
    r = client.post("/api/v1/device/ping", data=body, headers=h, content_type="application/json")
    assert r.status_code == 200 and r.get_json()["device"] == j["device_id"]
    assert client.post("/api/v1/device/ping", data=body, headers={**h, "X-Device-Timestamp": "1"}).status_code == 401
    assert client.post("/api/v1/device/ping").status_code == 401


# ---- Task 39: the FCM token alphabet/length rule of PUT /device/fcm-token applies at registration too ----

@pytest.mark.parametrize("bad", ["short-token", "x" * 4097, "a" * 19 + " ", "a" * 30 + "\u200b", "a" * 30 + "\u202e",
                                 "tok\u00e9" + "a" * 30, "a" * 30 + "\n", "a/b+c=" + "a" * 30])
def test_register_rejects_a_malformed_fcm_token_without_spending_the_code(client, services, user, bad, caplog):
    p = issue(client, user)
    dev = Dev()
    r = client.post("/api/v1/device/register", json=reg_body(dev, p["token"], fcm=bad))
    assert r.status_code == 422 and r.json == {"error": "bad_fcm_token"}
    assert bad not in r.get_data(as_text=True)
    assert all(bad not in rec.getMessage() for rec in caplog.records)          # classes only, never the token
    assert any("classes=" in rec.getMessage() for rec in caplog.records)
    # the code is still usable with a proper token
    assert client.post("/api/v1/device/register", json=reg_body(dev, p["token"])).status_code == 201


def test_register_accepts_a_real_shaped_fcm_token(client, services, user):
    real = "dQw4w9WgXcQ:APA91b" + "Hk-9_aZ" * 20
    p = issue(client, user)
    assert client.post("/api/v1/device/register", json=reg_body(Dev(), p["token"], fcm=real)).status_code == 201
