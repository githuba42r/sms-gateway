"""Temp server for the phone sign-in Chromium checks (never the user's dev server; a free port). Phone sign-in starts OFF so the
check can switch it on in admin settings. Accounts: admin boss, user alice (alice@example.com, no TOTP), user tina
(tina@example.com, TOTP on), each with one paired phone advertising phone_auth. FCM is a fake transport; a FAKE PHONE thread
opens every `auth` doorbell with the device's push key and posts the decision through the real signed device API, exactly like
the app. Test-only control routes (this script only): POST /__fakephone {"mode": "approve"|"wrong"|"ignore", "uv": bool},
POST /__clock {"advance": seconds}, GET /__totp (tina's current code). Usage: servepa.py PORT"""
import json, logging, pathlib, sys, tempfile, threading, time
WT = pathlib.Path(__file__).resolve().parents[3] / "server"
sys.path[:0] = [str(WT / "tests"), str(WT)]
import smsgw
assert pathlib.Path(smsgw.__file__).resolve().is_relative_to(WT), smsgw.__file__
from flask import jsonify, request
from e2e_helpers import FakeFcm, make_app, pair_device, USER_PW
from smsgw import totp
from smsgw.__main__ import make_server
from smsgw.crypto.doorbell import open_doorbell
from smsgw.identity import hash_password

logging.basicConfig(level=logging.WARNING)


class Clock:
    offset = 0.0
    def __call__(self): return time.time() + self.offset
    @property
    def t(self): return time.time() + self.offset


port = int(sys.argv[1])
tmp = pathlib.Path(tempfile.mkdtemp(prefix="smsgw-pa-"))
clock, fcm = Clock(), FakeFcm()
app, _, _ = make_app(tmp, clock, fcm=fcm, settings={"signup_requires_approval": False, "public_url": f"http://127.0.0.1:{port}"})
ns = app.extensions["smsgw"]

STATE = {"mode": "approve", "uv": True, "decisions": []}


@app.post("/__fakephone")
def _mode():
    STATE.update(request.get_json())
    return jsonify(ok=True)


@app.get("/__fakephone")
def _decisions():
    return jsonify(STATE)


@app.post("/__clock")
def _clock():
    clock.offset += float(request.get_json()["advance"])
    return jsonify(offset=clock.offset)


@app.get("/__totp")
def _totp():
    return jsonify(code=totp.code_at(secret, clock.t + 30))     # the next step: never the one used at enrolment


ns.repos.accounts.create("boss", role="admin", status="active", password_hash=hash_password(USER_PW, 1000), now=1000)
phones = {}
for name in ("alice", "tina"):
    ns.repos.accounts.create(name, role="user", status="active", password_hash=hash_password(USER_PW, 1000), now=1000,
                             email=f"{name}@example.com", email_verified=True)
    c = app.test_client()
    csrf = {"X-CSRF-Token": c.post("/api/v1/auth/login", json={"username": name, "password": USER_PW}).json["csrf_token"]}
    dev = pair_device(c, csrf, clock, name=f"{name.title()}'s Pixel", fcm_token=f"fcm-{name}-" + "x" * 20)
    assert dev.post("/api/v1/device/heartbeat", {"battery": 80, "caps": ["phone_auth"]}).status_code == 200
    phones[name] = dev
tf = ns.services.twofactor
secret, _ = tf.begin(ns.repos.accounts.by_username("tina"))
assert tf.confirm(ns.repos.accounts.by_username("tina"), totp.code_at(secret, clock.t))

def fake_phone():
    seen = 0
    while True:
        time.sleep(0.3)
        calls = list(fcm.calls)
        for _, _, body in calls[seen:]:
            m = body["message"]
            for name, dev in phones.items():
                if m["token"] != ns.repos.devices.get(dev.device_id).fcm_token:
                    continue
                p = open_doorbell(dev.push_key, m["data"])
                if p["type"] != "auth" or STATE["mode"] == "ignore":
                    continue
                time.sleep(1.0)                                # a person reads the screen and taps
                n = p["n"] if STATE["mode"] == "approve" else (p["n"] % 89) + 10 if (p["n"] % 89) + 10 != p["n"] else 11
                r = dev.post(f"/api/v1/device/auth/{p['rid']}/decision",
                             {"decision": "approve", "account_id": p["aid"], "mobile": p["m"], "state": p["st"],
                              "chosen_number": n, "decided_ts": int(clock.t), "uv": bool(STATE["uv"])})
                STATE["decisions"].append({"who": name, "status": r.status_code, "body": r.json})
        seen = len(calls)


threading.Thread(target=fake_phone, daemon=True).start()
srv = make_server(app, ns.services.settings, host="127.0.0.1", port=port)
print("READY", port, flush=True)
srv.run()
