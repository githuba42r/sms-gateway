"""Temp server for Task 64 checks (never the user's dev server): alice, phone "Pixel 8" advertising mms_send (SIM 1 limit 600 KB),
phone "Old Phone" without it, contacts (Ann Lee with two numbers, Bob Builder), threads with Ann and Bob. Usage: serve64.py PORT"""
import datetime, logging, pathlib, sys, tempfile, time
sys.path[:0] = ["/home/philg/src/AndroidStudioProjects/SMSGateway/server/tests", "/home/philg/src/AndroidStudioProjects/SMSGateway/server"]
from e2e_helpers import make_app, user_session, pair_device
from smsgw.__main__ import make_server

logging.basicConfig(level=logging.WARNING)


class RealClock:
    def __call__(self): return time.time()
    @property
    def t(self): return time.time()


port = int(sys.argv[1])
tmp = pathlib.Path(tempfile.mkdtemp(prefix="smsgw-t64-"))
clock = RealClock()
app, fcm, hook = make_app(tmp, clock, settings={"signup_requires_approval": False, "public_url": f"http://127.0.0.1:{port}"})
uc = app.test_client(); csrf = user_session(uc, "alice")
phone = pair_device(uc, csrf, clock, name="Pixel 8", fcm_token="fcm-pixel-" + "x" * 20)
r = phone.post("/api/v1/device/heartbeat", {"battery": 80, "network": "wifi", "app_version": "1.0", "caps": ["mms_recv", "mms_send"],
                                            "sims": [{"subscription_id": 1, "number": "+61400000009", "label": "SIM 1", "mms_max_bytes": 600 * 1024}]})
assert r.status_code == 200, r.json
old = pair_device(uc, csrf, clock, name="Old Phone", fcm_token="fcm-old-" + "y" * 20)
r = old.post("/api/v1/device/heartbeat", {"battery": 50, "network": "wifi", "app_version": "0.9",
                                          "sims": [{"subscription_id": 1, "number": "+61400000008", "label": "SIM 1"}]})
assert r.status_code == 200, r.json

today = datetime.datetime.combine(datetime.date.today(), datetime.time())
def at(days_ago, h, m): return int((today - datetime.timedelta(days=days_ago)).replace(hour=h, minute=m).timestamp() * 1000)

ANN, ANN2, BOB, CAT = "+61412345678", "+61455555555", "+61433333333", "+61444444444"
rows = [("a1", "in", ANN, "Hi, are we still on for Friday?", at(2, 10, 15)), ("a2", "out", ANN, "Yes!", at(2, 10, 22)),
        ("b1", "in", BOB, "Your parcel is at the depot.", at(1, 14, 0)), ("c1", "in", CAT, "Hello from Cat", at(1, 15, 0))]
msgs = [{"device_msg_id": i, "direction": d, "address": a, "body": b, "sim_subscription_id": 1, "ts_ms": t} for i, d, a, b, t in rows]
r = phone.post("/api/v1/device/messages", {"messages": msgs}); assert r.status_code == 200, r.json
r = phone.post("/api/v1/device/contacts", {"sync_id": "sync-0001", "seq": 0, "final": True, "contacts": [
    {"id": "c1", "name": "Ann Lee", "numbers": [{"number": ANN, "label": "mobile"}, {"number": ANN2, "label": "work"}]},
    {"id": "c2", "name": "Bob Builder", "numbers": [{"number": BOB, "label": "work"}]}]})
assert r.status_code == 200, r.json
srv = make_server(app, app.extensions["smsgw"].services.settings, host="127.0.0.1", port=port)
print("READY", port, flush=True)
srv.run()
