from pathlib import Path
import hashlib
import hmac
import json

from smsgw.crypto.doorbell import open_doorbell
from smsgw.pairing import load_public_key, verify_signature

from e2e_helpers import DeviceClient, make_app, user_session
from jobs.conftest import Clock


def test_full_flow(tmp_path):
    clock = Clock()
    app, fcm, hook = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)

    # pairing -> register
    r = c.post("/api/v1/devices/pair", headers=csrf)
    assert r.status_code == 200
    qr = json.loads(r.json["payload_json"])
    dev = DeviceClient(c, clock)
    assert dev.register(qr["token"]).status_code == 201
    assert c.put("/api/v1/account/default-device", json={"device_id": dev.device_id},
                 headers=csrf).status_code == 200

    # webhook
    r = c.post("/api/v1/webhooks", headers=csrf, json={
        "url": "https://hooks.example.com/x",
        "events": ["message.sent", "message.delivered", "message.received"]})
    assert r.status_code == 201, r.json
    secret = r.json["secret"]

    # send -> doorbell
    r = c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "hello"})
    assert r.status_code == 202, r.json
    job_id = r.json["jobs"][0]["id"]
    assert len(fcm.calls) == 1
    bell = open_doorbell(dev.push_key, fcm.data())
    assert bell["type"] == "send" and bell["push_id"] == job_id
    assert bell["server_url"] == "https://sms.example.com"

    # pull + manifest signature against the key from the QR payload
    r = dev.post("/api/v1/device/jobs/pull")
    assert r.status_code == 200
    assert verify_signature(load_public_key(qr["pk"]), r.headers["X-Manifest-Signature"], r.data)
    m = json.loads(r.data)
    assert m["job_id"] == job_id and m["to"] == "+61412345678" and m["text"] == "hello"
    assert dev.post("/api/v1/device/jobs/pull").status_code == 204

    # report sent / delivered
    assert dev.post(f"/api/v1/device/jobs/{job_id}/report", {"state": "sent"}).json["state"] == "sent"
    assert dev.post(f"/api/v1/device/jobs/{job_id}/report", {"state": "delivered"}).json["state"] == "delivered"
    assert c.get(f"/api/v1/messages/{job_id}").json["state"] == "delivered"

    # webhooks fire via the scheduler
    sched = app.extensions["scheduler"]
    assert sched.tick(clock.t) is True
    events = []
    for url, headers, body, _ in hook.calls:
        want = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        assert headers["X-Signature"] == want
        events.append(headers["X-Webhook-Event"])
    assert sorted(events) == ["message.delivered", "message.sent"]
    for _, headers, body, _ in hook.calls:
        d = json.loads(body)
        assert d["message"]["id"] == job_id
        assert d["event"] == headers["X-Webhook-Event"]

    # inbound upload -> conversation
    r = dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": "m1", "direction": "in", "address": "+61498765432", "body": "yo",
         "sim_subscription_id": 1, "ts_ms": int(clock.t * 1000)}]})
    assert r.status_code == 200 and r.json["stored"] == 1
    convs = c.get("/api/v1/conversations").json["conversations"]
    assert sorted(x["address"] for x in convs) == ["+61412345678", "+61498765432"]   # Task 53: the sent job is a conversation too
    msgs = c.get("/api/v1/messages?conversation=%2B61498765432").json["messages"]
    assert msgs[0]["body"] == "yo"
    sched.tick(clock.t)
    assert "message.received" in [h[1]["X-Webhook-Event"] for h in hook.calls]

    # heartbeat, probe, resync
    r = dev.post("/api/v1/device/heartbeat", {"battery": 80, "network": "wifi"})
    assert r.status_code == 200
    n = len(fcm.calls)
    assert c.post(f"/api/v1/devices/{dev.device_id}/probe", headers=csrf).status_code == 202
    assert open_doorbell(dev.push_key, fcm.data())["type"] == "ping"
    assert c.post(f"/api/v1/devices/{dev.device_id}/resync", headers=csrf).status_code == 202
    assert open_doorbell(dev.push_key, fcm.data())["type"] == "sync"
    assert len(fcm.calls) == n + 2


def test_lease_expiry_is_at_most_once_through_scheduler(tmp_path):
    clock = Clock()
    app, fcm, hook = make_app(tmp_path, clock)
    c = app.test_client()
    csrf = user_session(c)
    qr = json.loads(c.post("/api/v1/devices/pair", headers=csrf).json["payload_json"])
    dev = DeviceClient(c, clock)
    dev.register(qr["token"])
    c.put("/api/v1/account/default-device", json={"device_id": dev.device_id}, headers=csrf)
    job_id = c.post("/api/v1/messages", headers=csrf,
                    json={"to": "+61412345678", "text": "once"}).json["jobs"][0]["id"]
    assert dev.post("/api/v1/device/jobs/pull").status_code == 200
    rings = len(fcm.calls)
    clock.t += 500   # lease (120 s) lapsed, doorbell retry (30 min) not yet due
    app.extensions["scheduler"].tick(clock.t)
    assert c.get(f"/api/v1/messages/{job_id}").json["state"] == "unknown"
    clock.t += 3600
    app.extensions["scheduler"].tick(clock.t)
    assert len(fcm.calls) == rings
    assert dev.post("/api/v1/device/jobs/pull").status_code == 204


def _project_version():
    props = dict(l.split("=", 1) for l in (Path(__file__).resolve().parents[2] / "version.properties").read_text().split() if "=" in l)
    return f"{props['MAJOR']}.{props['MINOR']}.{props['PATCH']}"


def test_healthz(tmp_path):
    app, *_ = make_app(tmp_path, Clock())
    r = app.test_client().get("/healthz")
    assert r.status_code == 200 and r.json["ok"] is True and r.json["version"] == _project_version()
    assert set(r.json) == {"ok", "version"}


def test_setup_reachable_and_keys_created(tmp_path):
    app, *_ = make_app(tmp_path, Clock())
    r = app.test_client().get("/setup")
    assert r.status_code == 200 and b"<form" in r.data
    mk, sk = tmp_path / "keys" / "master.key", tmp_path / "keys" / "server.pem"
    assert len(mk.read_bytes()) == 32 and (mk.stat().st_mode & 0o777) == 0o600
    before = (mk.read_bytes(), sk.read_bytes())
    make_app(tmp_path, Clock())     # restart keeps the same keys
    assert (mk.read_bytes(), sk.read_bytes()) == before
    assert (mk.stat().st_mode & 0o777) == 0o600
    assert sorted(p.name for p in mk.parent.iterdir()) == ["master.key", "server.pem"]   # no temp files


def test_master_key_with_loose_permissions_refused(tmp_path):
    import pytest
    from smsgw.app import load_master_key
    p = tmp_path / "m"
    p.write_bytes(b"k" * 32)
    p.chmod(0o640)
    with pytest.raises(ValueError, match="group/others"):
        load_master_key(p)


def test_master_key_creation_race(tmp_path):
    import threading
    from smsgw.app import load_master_key
    p, out = tmp_path / "k" / "m", []
    bar = threading.Barrier(8)

    def w():
        bar.wait()
        out.append(load_master_key(p))
    ts = [threading.Thread(target=w) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(out) == 8 and len(set(out)) == 1
