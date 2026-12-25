"""Contract with the Android app: replays the exact request bodies the phone builds (docs/test-vectors-mms.json `contract`, asserted on
the phone side by android/.../mms/MmsContractTest.kt) against the real app, and checks the responses the phone parses."""
import hashlib
import json
from pathlib import Path

from smsgw import mms as mmsmod
from smsgw.config import Settings
from smsgw.messages import MAX_BODY_CHARS  # noqa: F401  (the phone truncates bodies to the same limit)

from mms.conftest import JPEG

C = json.loads((Path(__file__).resolve().parents[3] / "docs" / "test-vectors-mms.json").read_text())["contract"]


def _raw(w, method, path, data, dev=None):
    """Signed exactly as the phone does: METHOD|path|sha256hex(body)|ts (DeviceAuthHeaders.message / messageWithDigest)."""
    d = dev or w.dev
    ts = str(int(w.clock.t))
    msg = f"{method}|{path}|{hashlib.sha256(data).hexdigest()}|{ts}".encode()
    h = {"Authorization": f"Bearer {d.auth}", "X-Device-Timestamp": ts, "X-Device-Signature": d.key.sign(msg),
         "Content-Type": "application/octet-stream" if method == "PUT" else "application/json"}
    return getattr(d.c, method.lower())(path, data=data, headers=h)


def _post(w, path, body, dev=None):
    return _raw(w, "POST", path, json.dumps(body, separators=(",", ":")).encode(), dev)


def test_constants_agree_with_the_server():
    k = C["constants"]
    s = Settings.__dataclass_fields__
    assert s["mms_send_fallback_limit"].default == k["fallback_limit_bytes"]
    assert mmsmod.PDU_OVERHEAD == k["pdu_overhead_bytes"]
    assert s["mms_max_part_bytes"].default == k["max_part_bytes"]
    assert s["mms_max_message_bytes"].default == k["max_message_bytes"]
    assert mmsmod.MAX_PARTS == k["max_parts"] and mmsmod.MAX_MMS_ID == k["max_mms_message_id_chars"]
    assert mmsmod.THUMB_MAX_BYTES == k["thumb_max_bytes"]


def test_heartbeat_body_is_accepted_and_sets_caps_and_limits(mw):
    hb = C["heartbeat"]
    r = _post(mw, "/api/v1/device/heartbeat", hb["body"])
    assert r.status_code == 200, r.json
    d = mw.client.get("/api/v1/devices", headers=mw.csrf).json["devices"][0]
    assert d["caps"] == hb["caps_after"]
    assert {str(s["subscription_id"]): s["mms_max_bytes"] for s in d["sims"]} == hb["sims_after"]
    # a phone without READ_SMS / SEND_SMS (or Beta off) sends caps [] and no sims: the capability is dropped, nothing else breaks
    r = _post(mw, "/api/v1/device/heartbeat", hb["body_no_caps_granted"])
    assert r.status_code == 200, r.json
    assert mw.client.get("/api/v1/devices", headers=mw.csrf).json["devices"][0]["caps"] == hb["caps_after_no_caps_granted"]


def test_register_caps_and_sim_limit(mw):
    from e2e_helpers import DeviceClient
    r = mw.client.post("/api/v1/devices/pair", headers=mw.csrf)
    dc = DeviceClient(mw.app.test_client(), mw.clock)
    tok = json.loads(r.json["payload_json"])["token"]
    fcm = "fcm-contract".ljust(20, "0")
    body = {"token": tok, "fcm_token": fcm, "name": "Phone", "model": "SM-S931B", "device_pubkey": dc.key.pem(),
            "signature": dc.key.sign(f"{fcm}|{tok}".encode()), **C["register"]}
    r = dc.c.post("/api/v1/device/register", json=body)
    assert r.status_code == 201, r.json
    d = mw.ns.repos.devices.get(r.json["device_id"])
    assert json.loads(d.caps) == C["register"]["caps"]
    assert mw.ns.repos.devices.list_sims(d.id)[0].mms_max_bytes == C["register"]["sims"][0]["mms_max_bytes"]


def test_metadata_parts_missing_and_status_codes(mw):
    up = C["mms_upload"]
    r = _post(mw, "/api/v1/device/messages", up["body"])
    assert r.status_code == 200 and r.json == up["response"], r.json
    r = _post(mw, "/api/v1/device/messages", up["body"])                     # the phone re-sends metadata every run (resumable)
    assert r.status_code == 200 and r.json == up["response_again"], r.json

    pp = C["part_put"]
    data = bytes.fromhex(pp["body_hex"])
    assert hashlib.sha256(data).hexdigest() == pp["sha256"]
    assert pp["path"] == f"/api/v1/device/messages/{pp['device_msg_id']}/parts/{pp['ordinal']}"
    r = _raw(mw, "PUT", pp["path"], data)
    assert r.status_code == 200 and r.json == pp["response"], r.json
    r = _raw(mw, "PUT", pp["path"], data)
    assert r.status_code == 200 and r.json == pp["response_again"]
    pm = C["part_missing"]
    r = _raw(mw, "PUT", pm["path"], b"")
    assert r.status_code == 200 and r.json == pm["response"], r.json
    tp = C["thumb_put"]
    r = _raw(mw, "PUT", tp["path"], bytes.fromhex(tp["body_hex"]))
    assert r.status_code == 200 and r.json == tp["response"], r.json
    # now nothing more is needed: an item that appears only as a parts_needed key (here with []) counts as acknowledged
    r = _post(mw, "/api/v1/device/messages", up["body"])
    k_in = pp["device_msg_id"]
    assert r.json["parts_needed"][k_in] == [] and k_in in r.json["acked"]
    m = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, k_in)
    states = {a.ordinal: a.state for a in mw.ns.repos.attachments.for_message(m.id)}
    assert states == {0: "ready", 1: "missing", 2: "ready"}

    st = C["part_status"]
    # 422 size_mismatch: the body is not the declared size (the phone then marks the part missing)
    up2 = json.loads(json.dumps(up["body"]))
    it = up2["messages"][0]
    it["device_msg_id"], it["mms_message_id"] = "b" * 64, "<other@mmsc.example>"
    up2["messages"] = [it]
    assert _post(mw, "/api/v1/device/messages", up2).status_code == 200
    r = _raw(mw, "PUT", f"/api/v1/device/messages/{'b' * 64}/parts/0", data + b"x")
    assert r.status_code == st["size_mismatch"] and r.json["error"] == "size_mismatch"
    # 404: unknown message (the phone re-sends the metadata later)
    assert _raw(mw, "PUT", f"/api/v1/device/messages/{'c' * 64}/parts/0", data).status_code == st["unknown_message"]
    # 410: deleted on the gateway (the phone drops the MMS)
    m2 = mw.ns.repos.messages.get_by_device_msg(mw.dev.device_id, "b" * 64)
    assert mw.client.delete(f"/api/v1/messages/{m2.id}", headers=mw.csrf, json={"confirm": "delete"}).status_code == 200
    r = _raw(mw, "PUT", f"/api/v1/device/messages/{'b' * 64}/parts/0", data)
    assert r.status_code == st["deleted"]
    assert _raw(mw, "PUT", f"/api/v1/device/messages/{'b' * 64}/parts/1/missing", b"").status_code == st["deleted"]


def test_quota_full_is_507(small):
    st = C["part_status"]
    big = JPEG + b"\x00" * 400                         # 2461 bytes: under the 4096-byte part cap; three exceed the 6000-byte quota
    k = "d" * 64
    it = {"device_msg_id": k, "direction": "in", "address": "+61412345678", "body": "", "sim_subscription_id": 1,
          "ts_ms": 1766657700000, "kind": "mms",
          "parts": [{"ordinal": o, "content_type": "image/jpeg", "size": len(big), "role": "content"} for o in range(3)]}
    assert _post(small, "/api/v1/device/messages", {"messages": [it]}).json["parts_needed"] == {k: [0, 1, 2]}
    assert _raw(small, "PUT", f"/api/v1/device/messages/{k}/parts/0", big).status_code == 200
    assert _raw(small, "PUT", f"/api/v1/device/messages/{k}/parts/1", big).status_code == 200
    r = _raw(small, "PUT", f"/api/v1/device/messages/{k}/parts/2", big)
    assert r.status_code == st["quota_exceeded"] and r.json["error"] == "quota_exceeded"


def test_manifest_shape_is_what_the_phone_parses(mw):
    aid = mw.staged(JPEG, "image/jpeg", "beach.jpg")
    mw.send([aid], text="")
    r = mw.pull()
    m = json.loads(r.data)
    spec = C["manifest"]
    assert sorted(m) == spec["keys"] == sorted(spec["example"])
    assert all(sorted(a) == spec["attachment_keys"] for a in m["attachments"])
    ex = spec["example"]
    for k, v in m.items():                         # same JSON types as the example the phone's test parses
        assert type(v) is type(ex[k]) or (v is None or ex[k] is None), k
    a = m["attachments"][0]
    assert isinstance(a["size"], int) and len(a["sha256"]) == 64 and a["name"] == "beach.jpg"
    assert m["kind"] == "mms" and m["text"] == "" and m["subject"] is None


def test_report_bodies_and_every_phone_reason_are_accepted(mw):
    rep = C["report"]
    jid = mw.send([mw.staged()]).json["jobs"][0]["id"]
    mw.pull()
    r = _post(mw, f"/api/v1/device/jobs/{jid}/report", rep["sent"])
    assert r.status_code == 200 and r.json["state"] == "sent", r.json
    assert mw.ns.repos.jobs.get(jid).mms_message_id_blind
    for reason in rep["failed_reasons"]:            # the server takes any reason string (<= 200 chars), never an allow-list
        jid = mw.send([mw.staged()]).json["jobs"][0]["id"]
        mw.clock.t += 1
        assert mw.pull().status_code == 200
        r = _post(mw, f"/api/v1/device/jobs/{jid}/report", {"state": "failed", "reason": reason})
        assert r.status_code == 200, (reason, r.json)
        assert mw.ns.repos.jobs.get(jid).failure_reason == reason
