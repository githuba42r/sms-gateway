const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const E = require(path.join(__dirname, "../../../smsgw/web/static/events.js"));
const P = require(path.join(__dirname, "../../../smsgw/web/static/pairmodel.js"));

// A fake EventSource and fake timers.
function world() {
  const sources = [], pending = [];
  let now = 0;
  const timers = {
    setTimeout(fn, ms) { const h = { fn, at: now + ms, done: false }; pending.push(h); return h; },
    clearTimeout(h) { if (h) { h.done = true; } }
  };
  function advance(ms) {
    now += ms;
    for (const h of pending.slice()) { if (!h.done && h.at <= now) { h.done = true; h.fn(); } }
  }
  function factory(url) {
    const s = { url, listeners: {}, closed: false, onopen: null, onerror: null,
      addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
      close() { this.closed = true; },
      emit(type, data, id) { (this.listeners[type] || []).forEach((fn) => fn({ data, lastEventId: id || "" })); } };
    sources.push(s);
    return s;
  }
  return { sources, timers, advance, factory, pending };
}

function stream(w, extra) {
  return E.createStream(Object.assign({ url: "/api/v1/events", factory: w.factory, timers: w.timers, random: () => 0.5 }, extra || {}));
}

test("parse: frames, multi-line data, comments, retry, CRLF and a partial tail", () => {
  const r = E.parse("retry: 3000\n: connected\n\nid: ab-1\nevent: device.paired\ndata: {\"a\":1}\n\r\n: keepalive\n\nevent: x\ndata: l1\ndata: l2\n\nid: ab-2\nevent: half");
  assert.deepStrictEqual(r.frames, [
    { event: "message", data: null, id: null, retry: 3000 },
    { event: "device.paired", data: "{\"a\":1}", id: "ab-1", retry: null },
    { event: "x", data: "l1\nl2", id: null, retry: null }]);
  assert.strictEqual(r.rest, "id: ab-2\nevent: half");
});

test("parseData accepts JSON objects only", () => {
  assert.deepStrictEqual(E.parseData("{\"a\":1}"), { a: 1 });
  for (const bad of ["[1]", "null", "3", "nope", undefined, "{"]) { assert.strictEqual(E.parseData(bad), null); }
});

test("backoff doubles from 1 s to a 30 s ceiling (Task 50), with jitter in [base/2, base]", () => {
  assert.strictEqual(E.backoff(0, () => 1), 1000);
  assert.strictEqual(E.backoff(0, () => 0), 500);
  assert.strictEqual(E.backoff(3, () => 1), 8000);
  assert.strictEqual(E.backoff(20, () => 1), 30000);
  assert.strictEqual(E.backoff(20, () => 0), 15000);
});

test("withLastId appends the resume id safely", () => {
  assert.strictEqual(E.withLastId("/e", null), "/e");
  assert.strictEqual(E.withLastId("/e", "ab-3"), "/e?last_event_id=ab-3");
  assert.strictEqual(E.withLastId("/e?x=1", "a b"), "/e?x=1&last_event_id=a%20b");
});

test("dispatches typed events with parsed data and tracks the last id", () => {
  const w = world(), s = stream(w), got = [];
  s.on("device.paired", (d, id) => got.push([d, id]));
  s.start();
  const src = w.sources[0];
  src.onopen();
  assert.strictEqual(s.state(), "open");
  src.emit("device.paired", "{\"device_id\":\"d1\"}", "ab-7");
  src.emit("device.paired", "not json", "ab-8");          // ignored, but the id still counts
  assert.deepStrictEqual(got, [[{ device_id: "d1" }, "ab-7"]]);
  assert.strictEqual(s.lastId(), "ab-8");
});

test("handlers registered after start are attached to the live source", () => {
  const w = world(), s = stream(w), got = [];
  s.start();
  s.on("job.updated", (d) => got.push(d.state));
  w.sources[0].emit("job.updated", "{\"state\":\"sent\"}", "ab-1");
  assert.deepStrictEqual(got, ["sent"]);
});

test("an error closes the source and reconnects with backoff and the last id", () => {
  const w = world(), s = stream(w), states = [];
  s.onState((st) => states.push(st));
  s.on("x", () => {});
  s.start();
  w.sources[0].onopen();
  w.sources[0].emit("x", "{}", "ab-5");
  w.sources[0].onerror();
  assert.ok(w.sources[0].closed);
  assert.strictEqual(s.state(), "down");
  w.advance(749);                                          // attempt 0: 1000/2 + 0.5 * 1000/2 = 750 ms
  assert.strictEqual(w.sources.length, 1, "waits for the backoff");
  w.advance(1);
  assert.strictEqual(w.sources.length, 2);
  assert.strictEqual(w.sources[1].url, "/api/v1/events?last_event_id=ab-5");
  w.sources[1].onerror();                                 // fails again before opening: attempt 1 waits 1500 ms
  w.advance(1499);
  assert.strictEqual(w.sources.length, 2);
  w.advance(1);
  assert.strictEqual(w.sources.length, 3);
  w.sources[2].onopen();
  assert.strictEqual(s.attempt(), 2, "an open alone does not reset the backoff (Task 50)");
  w.sources[2].emit("ping", "{}");
  assert.strictEqual(s.attempt(), 0, "the first message does");
  assert.deepStrictEqual(states, ["connecting", "open", "down", "connecting", "down", "connecting", "open"]);
});

test("a reconnect without any id seen is dispatched as resync; with an id the server decides", () => {
  const w = world(), s = stream(w), resyncs = [];
  s.on("resync", () => resyncs.push(1));
  s.start();
  w.sources[0].onopen();
  assert.strictEqual(resyncs.length, 0, "the first open is not a resync");
  w.sources[0].onerror(); w.advance(60000); w.sources[1].onopen();
  assert.strictEqual(resyncs.length, 1);
  w.sources[1].emit("resync", "{}", "ab-9");               // server-sent resync is dispatched too
  assert.strictEqual(resyncs.length, 2);
  w.sources[1].onerror(); w.advance(60000); w.sources[2].onopen();
  assert.strictEqual(resyncs.length, 2, "had an id: the server replays or sends resync itself");
});

test("events from a replaced source are ignored; stop cancels the retry", () => {
  const w = world(), s = stream(w), got = [];
  s.on("x", (d) => got.push(d));
  s.start();
  const old = w.sources[0];
  old.onerror();
  old.emit("x", "{\"late\":true}", "ab-1");
  assert.deepStrictEqual(got, []);
  s.stop();
  w.advance(120000);
  assert.strictEqual(w.sources.length, 1);
  assert.strictEqual(s.state(), "idle");
});

test("a throwing page handler does not stop other handlers", () => {
  const w = world(), s = stream(w), got = [];
  s.on("x", () => { throw new Error("page bug"); });
  s.on("x", () => got.push(1));
  s.start();
  w.sources[0].emit("x", "{}", "ab-1");
  assert.deepStrictEqual(got, [1]);
});

test("a factory that throws (no EventSource) just retries later", () => {
  const w = world();
  let n = 0;
  const s = E.createStream({ url: "/e", timers: w.timers, random: () => 0, factory: () => { n++; throw new Error("x"); } });
  s.start();
  assert.strictEqual(s.state(), "down");
  w.advance(500);
  assert.strictEqual(n, 2);
});

test("debounce collapses bursts", () => {
  const w = world();
  let n = 0;
  const f = E.debounce(() => n++, 200, w.timers);
  f(); f(); f();
  w.advance(199); assert.strictEqual(n, 0);
  w.advance(1); assert.strictEqual(n, 1);
});

test("debounce with a max wait still fires during a steady stream of calls", () => {
  const w = world();
  let n = 0;
  const f = E.debounce(() => n++, 200, w.timers, 1000);
  for (let i = 0; i < 20; i++) { f(); w.advance(100); }           // 2000 ms of calls 100 ms apart: never quiet for 200 ms
  assert.ok(n >= 1, "fired at least once");
  f(); w.advance(200); const before = n; w.advance(5000);
  assert.strictEqual(n, before);                                       // nothing left pending afterwards
});

// ---- pairing panel model ----
test("pair countdown", () => {
  assert.deepStrictEqual(P.countdown(1000, 1000), { expired: true, text: "This code has expired." });
  assert.deepStrictEqual(P.countdown(1000 + 15 * 60, 1000), { expired: false, text: "Expires in 15:00" });
  assert.deepStrictEqual(P.countdown(1065, 1000), { expired: false, text: "Expires in 1:05" });
});

test("the QR encodes the short pair URL, falling back to the old payload", () => {
  assert.strictEqual(P.qrText({ qr_text: "https://h/pair#code=ABCDEFGH", payload_json: "{...}" }), "https://h/pair#code=ABCDEFGH");
  assert.strictEqual(P.qrText({ payload_json: "{\"v\":1}" }), "{\"v\":1}");
  assert.strictEqual(P.qrText({ qr_text: "x".repeat(121), payload_json: "p" }), "p");
});

test("isMine matches the pending pairing id only", () => {
  assert.ok(P.isMine({ pairing_id: "p1" }, "p1"));
  assert.ok(!P.isMine({ pairing_id: "p2" }, "p1"));
  assert.ok(!P.isMine({}, null));
  assert.ok(!P.isMine(null, "p1"));
});

test("success text names the device (cleaned) and says when it re-paired", () => {
  assert.strictEqual(P.successText({ name: "Pixel 8" }), "Paired successfully: Pixel 8");
  assert.strictEqual(P.successText({ name: "Pixel", repaired: true }), "Paired again successfully: Pixel");
  assert.strictEqual(P.successText({ name: "a‮b" }, (s) => s.replace(/[‪-‮]/g, "")), "Paired successfully: ab");
  assert.strictEqual(P.successText({}), "Paired successfully: the phone");
});

test("hostOf", () => {
  assert.strictEqual(P.hostOf("https://sms.example.com:8443"), "sms.example.com:8443");
  assert.strictEqual(P.hostOf("https://sms.example.com/"), "sms.example.com");
});
