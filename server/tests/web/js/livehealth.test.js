// Task 50: live updates must not be the only way pairing success and device changes reach the page.
//  * SGEvents.createStream tracks health (any message, including the server's `ping`, within 30 s), reconnects a stream that
//    went silent (a proxy that buffers or silently drops it), backs off with jitter up to 30 s, resets the backoff only once a
//    message really arrived (no reconnect storm when a proxy accepts connections but delivers nothing);
//  * pollDue: the Devices safety poll runs every 15 s while the stream is down, every 60 s while it is healthy;
//  * SGPairModel.watch: while a code is pending the panel ALSO polls GET /api/v1/pairing/<id> every 3 s; success is rendered
//    once, from whichever signal arrives first.
const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const E = require(path.join(__dirname, "../../../smsgw/web/static/events.js"));
const P = require(path.join(__dirname, "../../../smsgw/web/static/pairmodel.js"));

function world() {
  const sources = [], pending = [];
  const w = { now: 0, sources, pending };
  w.timers = {
    setTimeout(fn, ms) { const h = { fn, at: w.now + ms, done: false }; pending.push(h); return h; },
    clearTimeout(h) { if (h) { h.done = true; } }
  };
  w.clock = () => w.now;
  // advance in small steps so that timers scheduled by timers run too
  w.advance = (ms, step) => {
    const end = w.now + ms;
    step = step || 100;
    while (w.now < end) {
      w.now = Math.min(end, w.now + step);
      for (const h of pending.slice()) { if (!h.done && h.at <= w.now) { h.done = true; h.fn(); } }
    }
  };
  w.factory = (url) => {
    const s = { url, listeners: {}, closed: false, onopen: null, onerror: null,
      addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
      close() { this.closed = true; },
      emit(type, data, id) { (this.listeners[type] || []).forEach((fn) => fn({ data, lastEventId: id || "" })); } };
    sources.push(s);
    return s;
  };
  w.live = () => sources.filter((s) => !s.closed);
  return w;
}

function stream(w, extra) {
  return E.createStream(Object.assign({ url: "/api/v1/events", factory: w.factory, timers: w.timers, random: () => 0.5,
                                        now: w.clock }, extra || {}));
}

test("backoff: 1 s doubling, capped at 30 s, jitter in [base/2, base]", () => {
  assert.strictEqual(E.MAX_MS, 30000);
  assert.strictEqual(E.backoff(0, () => 1), 1000);
  assert.strictEqual(E.backoff(4, () => 1), 16000);
  assert.strictEqual(E.backoff(5, () => 1), 30000);
  assert.strictEqual(E.backoff(50, () => 1), 30000);
  assert.strictEqual(E.backoff(50, () => 0), 15000);
});

test("health: a ping within 30 s is healthy; open alone is not; silence or an error is not", () => {
  const w = world(), s = stream(w);
  s.start();
  assert.strictEqual(s.healthy(), false);
  assert.strictEqual(s.lastEventTs(), null);
  w.sources[0].onopen();
  assert.strictEqual(s.healthy(), false, "headers arrived but nothing was delivered yet");
  w.advance(1000);
  w.sources[0].emit("ping", "{}");
  assert.strictEqual(s.lastEventTs(), 1000);
  assert.strictEqual(s.healthy(), true);
  w.advance(29000);
  assert.strictEqual(s.healthy(), true);
  w.sources[0].emit("ping", "{}");
  w.advance(29900);
  assert.strictEqual(s.healthy(), true);
  w.advance(200);
  assert.strictEqual(s.healthy(), false, "30 s without a message");
  const w2 = world(), s2 = stream(w2);
  s2.start(); w2.sources[0].onopen(); w2.sources[0].emit("ping", "{}");
  w2.sources[0].onerror();
  assert.strictEqual(s2.healthy(), false);
});

test("any page event counts as a sign of life too, ping is never dispatched to pages", () => {
  const w = world(), s = stream(w), got = [];
  s.on("device.updated", () => got.push("u"));
  s.on("ping", () => got.push("p"));
  s.start(); w.sources[0].onopen();
  w.advance(5000);
  w.sources[0].emit("device.updated", "{\"id\":\"d\"}", "ab-1");
  assert.strictEqual(s.lastEventTs(), 5000);
  w.sources[0].emit("ping", "{}");
  assert.deepStrictEqual(got, ["u"]);
  assert.strictEqual(s.lastId(), "ab-1", "a ping has no id and never moves the resume point");
});

test("a stream that stays silent (buffering proxy) is closed and reopened, with growing backoff", () => {
  const w = world(), s = stream(w);
  s.start();
  w.sources[0].onopen();                      // headers came through, but no bytes ever do
  w.advance(34000);
  assert.strictEqual(w.sources.length, 1, "not yet: allowed 35 s of silence");
  w.advance(1100);
  assert.ok(w.sources[0].closed, "silent stream closed");
  assert.strictEqual(s.state(), "down");
  w.advance(1000);
  assert.strictEqual(w.sources.length, 2, "reconnected after 750 ms");
  w.sources[1].onopen();
  w.advance(40000);
  assert.ok(w.sources[1].closed);
  assert.strictEqual(s.attempt(), 2, "open without a message does not reset the backoff");
});

test("no reconnect storm: a proxy that accepts and drops at once is retried about every 15-30 s once backed off", () => {
  const w = world(), s = stream(w);
  s.start();
  for (let t = 0; t < 300000; t += 100) {
    const cur = w.live()[0];
    if (cur && !cur.opened) { cur.opened = true; cur.onopen(); cur.onerror(); }
    w.advance(100);
  }
  assert.ok(w.sources.length <= 20, w.sources.length);     // 6 quick tries, then one per 22.5 s (30 s, jitter 0.5)
  assert.ok(w.sources.length >= 10, w.sources.length);
});

test("the first message resets the backoff", () => {
  const w = world(), s = stream(w);
  s.start();
  w.sources[0].onerror(); w.advance(1000);
  w.sources[1].onerror(); w.advance(2000);
  assert.strictEqual(s.attempt(), 2);
  w.sources[2].onopen();
  assert.strictEqual(s.attempt(), 2);
  w.sources[2].emit("ping", "{}");
  assert.strictEqual(s.attempt(), 0);
});

test("a healthy stream is left alone (pings every 10 s for 5 minutes)", () => {
  const w = world(), s = stream(w);
  s.start(); w.sources[0].onopen();
  for (let i = 0; i < 30; i++) { w.sources[0].emit("ping", "{}"); w.advance(10000); }
  assert.strictEqual(w.sources.length, 1);
  assert.strictEqual(s.healthy(), true);
});

test("reconnect resumes with the last id; without one the page gets a resync", () => {
  const w = world(), s = stream(w), resyncs = [];
  s.on("resync", () => resyncs.push(1));
  s.on("x", () => {});
  s.start(); w.sources[0].onopen(); w.sources[0].emit("ping", "{}");
  w.sources[0].onerror(); w.advance(1000); w.sources[1].onopen();
  assert.strictEqual(resyncs.length, 1);
  w.sources[1].emit("x", "{}", "ab-4");
  w.sources[1].onerror(); w.advance(1000);
  assert.strictEqual(w.sources[2].url, "/api/v1/events?last_event_id=ab-4");
});

test("stop cancels the watchdog", () => {
  const w = world(), s = stream(w);
  s.start(); w.sources[0].onopen();
  s.stop();
  w.advance(120000);
  assert.strictEqual(w.sources.length, 1);
  assert.strictEqual(w.pending.filter((h) => !h.done).length, 0);
});

test("pollDue: 15 s while down, 60 s while healthy", () => {
  assert.strictEqual(E.pollInterval(false), 15000);
  assert.strictEqual(E.pollInterval(true), 60000);
  assert.strictEqual(E.pollDue(14999, 0, false), false);
  assert.strictEqual(E.pollDue(15000, 0, false), true);
  assert.strictEqual(E.pollDue(59999, 0, true), false);
  assert.strictEqual(E.pollDue(60000, 0, true), true);
  assert.strictEqual(E.pollDue(1, null, true), true, "never loaded: due");
});

// ---- pairing panel: status poll + live event, success once ----
const flush = () => new Promise((r) => setImmediate(r));

function pairWorld(responses) {
  const w = world(), calls = [], paired = [], expired = [];
  const queue = responses.slice();
  const fetch = (id) => { calls.push(id); const r = queue.length > 1 ? queue.shift() : queue[0]; return typeof r === "function" ? r() : Promise.resolve(r); };
  const watcher = P.watch({ pairingId: "p1", fetch, timers: w.timers, onPaired: (d) => paired.push(d), onExpired: () => expired.push(1) });
  return { w, calls, paired, expired, watcher };
}
const PENDING = { ok: true, status: 200, data: { pairing_id: "p1", status: "pending", expires: 9 } };
const USED = { ok: true, status: 200, data: { pairing_id: "p1", status: "used", device_id: "d1", name: "Galaxy", repaired: false } };

test("statusAction", () => {
  assert.strictEqual(P.statusAction(PENDING), "wait");
  assert.strictEqual(P.statusAction(USED), "paired");
  assert.strictEqual(P.statusAction({ ok: true, status: 200, data: { status: "expired" } }), "expired");
  assert.strictEqual(P.statusAction({ ok: false, status: 404, data: { error: "not found" } }), "stop");
  for (const r of [{ ok: false, status: 0, data: null }, { ok: false, status: 500 }, { ok: false, status: 429 }, null, { ok: true, data: null }]) {
    assert.strictEqual(P.statusAction(r), "wait");
  }
  assert.strictEqual(P.POLL_MS, 3000);
});

test("polls every 3 s while pending and shows success from the poll", async () => {
  const t = pairWorld([PENDING, PENDING, USED]);
  assert.strictEqual(t.calls.length, 0);
  t.w.advance(3000); await flush();
  assert.deepStrictEqual(t.calls, ["p1"]);
  t.w.advance(3000); await flush();
  t.w.advance(3000); await flush();
  assert.strictEqual(t.calls.length, 3);
  assert.deepStrictEqual(t.paired, [{ pairing_id: "p1", device_id: "d1", name: "Galaxy", repaired: false }]);
  t.w.advance(30000); await flush();
  assert.strictEqual(t.calls.length, 3, "stopped after success");
  assert.strictEqual(t.watcher.done(), true);
});

test("live event first: success once, the poll stops, a late poll answer is ignored", async () => {
  let release;
  const slow = () => new Promise((r) => { release = () => r(USED); });
  const t = pairWorld([slow]);
  t.w.advance(3000); await flush();
  assert.strictEqual(t.calls.length, 1);
  assert.strictEqual(t.watcher.paired({ pairing_id: "p1", device_id: "d1", name: "Galaxy", repaired: false }), true);
  release(); await flush();
  assert.strictEqual(t.paired.length, 1);
  assert.strictEqual(t.watcher.paired({ pairing_id: "p1", name: "again" }), false, "idempotent");
  t.w.advance(30000); await flush();
  assert.strictEqual(t.calls.length, 1);
  assert.strictEqual(t.paired.length, 1);
});

test("poll first, then the live event: still one success", async () => {
  const t = pairWorld([USED]);
  t.w.advance(3000); await flush();
  assert.strictEqual(t.paired.length, 1);
  assert.strictEqual(t.watcher.paired({ pairing_id: "p1", name: "Galaxy" }), false);
  assert.strictEqual(t.paired.length, 1);
});

test("a live event for another code is ignored", async () => {
  const t = pairWorld([PENDING]);
  assert.strictEqual(t.watcher.paired({ pairing_id: "p2", name: "X" }), false);
  assert.strictEqual(t.paired.length, 0);
  assert.strictEqual(t.watcher.done(), false);
});

test("expired stops the poll; 404 stops it silently; errors keep polling", async () => {
  const a = pairWorld([{ ok: true, status: 200, data: { status: "expired" } }]);
  a.w.advance(3000); await flush();
  assert.strictEqual(a.expired.length, 1);
  a.w.advance(30000); await flush();
  assert.strictEqual(a.calls.length, 1);
  const b = pairWorld([{ ok: false, status: 404, data: {} }]);
  b.w.advance(3000); await flush();
  b.w.advance(30000); await flush();
  assert.strictEqual(b.calls.length, 1);
  assert.strictEqual(b.expired.length + b.paired.length, 0);
  const c = pairWorld([{ ok: false, status: 0, data: null }, Promise.reject.bind(Promise, new Error("x")), { ok: false, status: 503 }, USED]);
  for (let i = 0; i < 4; i++) { c.w.advance(3000); await flush(); }
  assert.strictEqual(c.calls.length, 4);
  assert.strictEqual(c.paired.length, 1);
});

test("never two requests in flight; stop() ends polling and ignores a late answer", async () => {
  let release;
  const t = pairWorld([() => new Promise((r) => { release = () => r(USED); })]);
  t.w.advance(3000); await flush();
  t.w.advance(9000); await flush();
  assert.strictEqual(t.calls.length, 1, "waits for the slow answer");
  t.watcher.stop();
  release(); await flush();
  assert.strictEqual(t.paired.length, 0);
  t.w.advance(30000); await flush();
  assert.strictEqual(t.calls.length, 1);
});

test("the live expiry also ends the watch", async () => {
  const t = pairWorld([PENDING]);
  assert.strictEqual(t.watcher.expired({ pairing_id: "p1" }), true);
  assert.strictEqual(t.expired.length, 1);
  t.w.advance(30000); await flush();
  assert.strictEqual(t.calls.length, 0);
});

test("hostOf gives host[:port] only, what the app's Server host field takes", () => {
  assert.strictEqual(P.hostOf("https://sms.dev.z42z.com"), "sms.dev.z42z.com");
  assert.strictEqual(P.hostOf("https://sms.dev.z42z.com/"), "sms.dev.z42z.com");
  assert.strictEqual(P.hostOf("https://sms.example.com:8443"), "sms.example.com:8443");
  assert.strictEqual(P.hostOf("http://10.0.0.5:8080/"), "10.0.0.5:8080");
  assert.strictEqual(P.hostOf("https://SMS.Example.com/base/path?x=1#y"), "sms.example.com");
  assert.strictEqual(P.hostOf("sms.example.com/"), "sms.example.com");
  assert.strictEqual(P.hostOf(" sms.example.com "), "sms.example.com");
  assert.strictEqual(P.hostOf(""), "");
});

// L1 (task 72): a tab hidden for 60 s closes its stream; becoming visible reopens it from the last id and asks pages to resync.
test("watchVisibility: hidden 60 s closes the stream, visible reopens with last id and a resync", () => {
  const w = world();
  const s = E.createStream({ url: "/e", factory: (u) => { const src = { url: u, closed: false, ls: {}, addEventListener(t, f) { (this.ls[t] = this.ls[t] || []).push(f); }, close() { this.closed = true; } }; w.sources.push(src); return src; }, timers: w.timers, now: w.clock, random: () => 0 });
  const resyncs = []; s.on("resync", () => resyncs.push(1)); s.on("message.new", () => {});
  s.start();
  const first = w.sources[0]; first.onopen();
  first.ls["message.new"][0]({ lastEventId: "42", data: "{}" });
  const doc = { hidden: false, l: [], addEventListener(t, f) { this.l.push(f); }, removeEventListener(t, f) { this.l = this.l.filter((x) => x !== f); }, flip(h) { this.hidden = h; this.l.forEach((f) => f()); } };
  const detach = E.watchVisibility(s, doc, 60000, w.timers);
  const tick = (ms) => { for (let i = 0; i < ms / 5000; i++) { w.advance(5000); (first.ls.ping || []).forEach((f) => f()); } };   // the server pings every 10 s
  doc.flip(true); tick(55000); assert.strictEqual(first.closed, false);
  doc.flip(false); tick(5000); assert.strictEqual(first.closed, false, "a short hide never closes it");
  doc.flip(true); tick(60000); assert.strictEqual(first.closed, true); assert.strictEqual(s.state(), "idle");
  assert.strictEqual(w.sources.length, 1, "no reconnect while suspended");
  doc.flip(false);
  assert.strictEqual(w.sources.length, 2); assert.ok(/last_event_id=42|Last-Event/i.test(w.sources[1].url) || w.sources[1].url.includes("42"));
  w.sources[1].onopen(); assert.strictEqual(resyncs.length, 1);
  detach(); assert.strictEqual(doc.l.length, 0);
});
