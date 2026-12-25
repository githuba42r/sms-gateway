"""Temp server for Task 63 checks (never the user's dev server): real waitress config on PORT, alice signed up, one paired phone,
synced contacts, threads on three different days (+ a 130-message thread to page through), a sender-id thread and a queued job.
Usage: serve56.py PORT"""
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
tmp = pathlib.Path(tempfile.mkdtemp(prefix="smsgw-t63-"))
clock = RealClock()
app, fcm, hook = make_app(tmp, clock, settings={"signup_requires_approval": False, "public_url": f"http://127.0.0.1:{port}"})
uc = app.test_client(); csrf = user_session(uc, "alice")
phone = pair_device(uc, csrf, clock, name="Pixel 8", fcm_token="fcm-pixel-" + "x" * 20)
phone.post("/api/v1/device/heartbeat", {"battery": 80, "network": "wifi", "app_version": "1.0"})

today = datetime.datetime.combine(datetime.date.today(), datetime.time())
def at(days_ago, h, m): return int((today - datetime.timedelta(days=days_ago)).replace(hour=h, minute=m).timestamp() * 1000)

ANN, BOB = "+61412345678", "+61433333333"
rows = [
    ("a1", "in", ANN, "Hi, are we still on for Friday?", at(3, 10, 15)),
    ("a2", "out", ANN, "Yes! 6pm at the usual place.", at(3, 10, 22)),
    ("a3", "in", ANN, "Great. I will bring the folding chairs and the long message that wraps over several lines so we can see how a long bubble behaves on a phone-sized screen.", at(2, 18, 40)),
    ("a4", "in", ANN, "Also: can you send me the address again?", at(2, 18, 41)),
    ("a5", "out", ANN, "12 Example Street, back gate.", at(1, 9, 5)),
    ("a6", "in", ANN, "Thanks!", at(1, 9, 6)),
    ("a7", "in", ANN, "Running 10 minutes late, sorry.", at(0, 0, 2)),
    ("o10", "in", ANN, "Ten days old", at(10, 9, 0)), ("o40", "in", ANN, "Forty days old", at(40, 9, 0)),
    ("o100", "in", ANN, "A hundred days old", at(100, 9, 0)), ("o200", "out", ANN, "Two hundred days old", at(200, 9, 0)),
    ("o400", "in", ANN, "Over a year old", at(400, 9, 0)),
    ("b1", "in", BOB, "Your parcel is at the depot.", at(1, 14, 0)),
    ("s1", "in", "ACME-Bank", "Your code is 482913. Do not share it.", at(0, 0, 1)),
] + [(f"long{n}", "in" if n % 3 else "out", "+61400000099", f"Archive message number {n}", at(30, 8, 0) + n * 60000) for n in range(130)]
msgs = [{"device_msg_id": i, "direction": d, "address": a, "body": b, "sim_subscription_id": 1, "ts_ms": t} for i, d, a, b, t in rows]
for k in range(0, len(msgs), 100):
    r = phone.post("/api/v1/device/messages", {"messages": msgs[k:k + 100]}); assert r.status_code == 200, r.json
r = phone.post("/api/v1/device/contacts", {"sync_id": "sync-0001", "seq": 0, "final": True, "contacts": [
    {"id": "c1", "name": "Ann Lee", "numbers": [{"number": ANN, "label": "mobile"}]},
    {"id": "c2", "name": "Bob Builder", "numbers": [{"number": BOB, "label": "work"}]}]})
assert r.status_code == 200, r.json
r = uc.post("/api/v1/messages", headers=csrf, json={"to": ANN, "text": "On my way now", "device_id": phone.device_id, "sim": None})
assert r.status_code == 202, r.json
app.extensions["smsgw"].repos.jobs.set_state(r.json["jobs"][0]["id"], "sent", int(time.time()))   # a terminal (deletable) job
srv = make_server(app, app.extensions["smsgw"].services.settings, host="127.0.0.1", port=port)
print("READY", port, flush=True)
srv.run()
