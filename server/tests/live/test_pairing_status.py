"""Task 50: ``GET /api/v1/pairing/<pairing_id>``, the cheap status the pairing panel polls while a code is pending, so a
successful pairing shows even when the live stream does not survive the proxy chain.

Owner only (any other account, an unknown id: 404), session only, no secrets (never the code or the token), no-store.
"""
from e2e_helpers import DeviceClient

from .test_events import _issue


def _url(pid):
    return f"/api/v1/pairing/{pid}"


def _register(lw, qr, name="Galaxy", hw=None, dev=None):
    dev = dev or DeviceClient(lw.app.test_client(), lw.clock)
    proof = qr["code"]
    body = {"code": proof, "fcm_token": "fcm-st-00000000000000000", "name": name, "device_pubkey": dev.key.pem(),
            "signature": dev.key.sign(f"fcm-st-00000000000000000|{proof}".encode()), "sims": []}
    if hw:
        body["hardware_id"] = hw
    r = dev.c.post("/api/v1/device/register", json=body)
    assert r.status_code == 201, r.json
    return dev, r.json


def test_pending(lw):
    qr = _issue(lw)
    r = lw.client.get(_url(qr["pairing_id"]))
    assert r.status_code == 200
    assert r.json == {"pairing_id": qr["pairing_id"], "status": "pending", "expires": qr["expires"]}
    assert r.headers["Cache-Control"] == "no-store"
    assert qr["code"] not in r.get_data(as_text=True) and qr["token"] not in r.get_data(as_text=True)


def test_used_names_the_device(lw):
    qr = _issue(lw)
    _, reg = _register(lw, qr, name="Galaxy S24")
    r = lw.client.get(_url(qr["pairing_id"]))
    assert r.status_code == 200
    assert r.json == {"pairing_id": qr["pairing_id"], "status": "used", "device_id": reg["device_id"],
                      "name": "Galaxy S24", "repaired": False}
    body = r.get_data(as_text=True)
    assert reg["device_auth"] not in body and reg["push_key_b64"] not in body


def test_used_reports_a_repair(lw):
    hw = "b" * 64
    dev, first = _register(lw, _issue(lw), name="Same", hw=hw)
    qr2 = _issue(lw)
    _register(lw, qr2, name="Same", hw=hw, dev=dev)
    j = lw.client.get(_url(qr2["pairing_id"])).json
    assert j["status"] == "used" and j["repaired"] is True and j["device_id"] == first["device_id"]


def test_used_shows_the_current_device_name(lw):
    qr = _issue(lw)
    _, reg = _register(lw, qr, name="Old name")
    assert lw.client.patch(f"/api/v1/devices/{reg['device_id']}", headers=lw.csrf, json={"name": "New name"}).status_code == 200
    assert lw.client.get(_url(qr["pairing_id"])).json["name"] == "New name"


def test_another_process_names_the_device_from_the_database(lw):
    """Task 39: the outcome is stored on the pairing token in the registration's own transaction, so another worker
    process (here: a second PairingService over the same database, no shared memory) or a restart names the device."""
    from smsgw.pairing import PairingService
    qr = _issue(lw)
    _, reg = _register(lw, qr, name="Other worker")
    p = lw.ns.services.pairing
    other = PairingService(lw.ns.repos, p._crypto, p._master, p._server_url, p._pem, now=lw.clock)
    assert other.status(lw.ns.repos.pairing.get(qr["pairing_id"]).account_id, qr["pairing_id"]) == {
        "pairing_id": qr["pairing_id"], "status": "used", "device_id": reg["device_id"], "name": "Other worker",
        "repaired": False}


def test_used_after_the_device_was_removed_has_no_details(lw):
    qr = _issue(lw)
    _, reg = _register(lw, qr)
    lw.ns.repos.devices.delete(reg["device_id"])
    assert lw.client.get(_url(qr["pairing_id"])).json == {"pairing_id": qr["pairing_id"], "status": "used"}


def test_expired(lw):
    qr = _issue(lw)
    lw.clock.t = qr["expires"] + 1
    assert lw.client.get(_url(qr["pairing_id"])).json == {"pairing_id": qr["pairing_id"], "status": "expired"}


def test_other_account_and_unknown_get_404(lw):
    qr = _issue(lw)
    bob, _, _ = lw.other_user("bob")
    r = bob.get(_url(qr["pairing_id"]))
    assert r.status_code == 404 and r.json == {"error": "not found"}
    assert lw.client.get(_url("0" * 32)).status_code == 404
    assert lw.client.get(_url("x" * 300)).status_code == 404


def test_requires_a_user_session(lw):
    qr = _issue(lw)
    assert lw.app.test_client().get(_url(qr["pairing_id"])).status_code == 401
    tok = lw.token(["read", "send"])
    assert lw.app.test_client().get(_url(qr["pairing_id"]), headers=tok).status_code == 401
    assert lw.admin.get(_url(qr["pairing_id"])).status_code == 403


def test_polling_every_3_s_for_a_whole_code_lifetime_is_not_rate_limited(lw):
    qr = _issue(lw)
    for _ in range(30):                  # 90 s worth of polls in a burst; the panel polls every 3 s
        assert lw.client.get(_url(qr["pairing_id"])).status_code == 200


def test_is_rate_limited_eventually(lw):
    qr = _issue(lw)
    codes = [lw.client.get(_url(qr["pairing_id"])).status_code for _ in range(130)]
    assert 429 in codes


def _typed(code):
    """What a person types from the panel: lower case, split in two with a dash/space."""
    return code[:4].lower() + "-" + code[4:].lower()


def test_real_register_with_a_typed_code_matches_the_panel_pairing_id(lw):
    """Coordinator follow-up: through the REAL register endpoint (code typed by hand, not the QR token), the live
    device.paired event carries exactly the pairing_id the panel got from POST /devices/pair, and the status endpoint
    reports `used` with the device name for that id."""
    s = lw.stream()
    qr = _issue(lw)
    dev = DeviceClient(lw.app.test_client(), lw.clock)
    typed = _typed(qr["code"])
    body = {"code": typed, "fcm_token": "fcm-ty-00000000000000000", "name": "Typed Phone", "device_pubkey": dev.key.pem(),
            "signature": dev.key.sign(f"fcm-ty-00000000000000000|{typed}".encode()), "sims": [], "hardware_id": "c" * 64}
    r = dev.c.post("/api/v1/device/register", json=body)
    assert r.status_code == 201, r.json
    ev = s.wait_event("device.paired")
    assert ev["data"]["pairing_id"] == qr["pairing_id"]
    assert ev["data"] == {"pairing_id": qr["pairing_id"], "device_id": r.json["device_id"], "name": "Typed Phone",
                          "repaired": False}
    st = lw.client.get(_url(qr["pairing_id"])).json
    assert st == {"pairing_id": qr["pairing_id"], "status": "used", "device_id": r.json["device_id"],
                  "name": "Typed Phone", "repaired": False}
    # the same phone pairs again (hardware_id, update in place) with another typed code: same contract, repaired
    qr2 = _issue(lw)
    typed2 = _typed(qr2["code"])
    body2 = dict(body, code=typed2, signature=dev.key.sign(f"fcm-ty-00000000000000000|{typed2}".encode()))
    assert dev.c.post("/api/v1/device/register", json=body2).status_code == 201
    assert s.until(lambda s: len(s.events("device.paired")) >= 2)
    ev2 = s.events("device.paired")[-1]
    assert ev2["data"]["pairing_id"] == qr2["pairing_id"] and ev2["data"]["repaired"] is True
    assert lw.client.get(_url(qr2["pairing_id"])).json["repaired"] is True
    s.close()
