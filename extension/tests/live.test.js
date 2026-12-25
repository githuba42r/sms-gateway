"use strict";
// Live updates (spec 2026-12-26 sections 8.2-8.4): the SSE parser, capped exponential backoff, the reconnect loop (abort on
// close, "unavailable" answers) and client.openEvents with the key proof.
const test = require("node:test");
const assert = require("node:assert");
const { fakeIndexedDB, fakeStorage, streamFrom, verifyProof } = require("./fakes.js");

const local = {};
globalThis.self = { chrome: { storage: fakeStorage(local, {}) } };
const L = require("../src/live.js");

function collect() { const evs = []; const p = L.parser((e) => evs.push(e)); return { evs, p }; }
const te = new TextEncoder();

test("parser: event/data/id fields, multi-line data, default type, one leading space stripped", () => {
  const { evs, p } = collect();
  p.push("event: contacts.synced\ndata: {\"count\":2}\nid: 1-1\n\n");
  p.push("data: line one\ndata:line two\ndata:  two spaces\n\n");
  p.push("event:contacts.changed\ndata\n\n");
  assert.deepStrictEqual(evs, [
    { event: "contacts.synced", data: "{\"count\":2}", id: "1-1" },
    { event: "message", data: "line one\nline two\n two spaces", id: "1-1" },
    { event: "contacts.changed", data: "", id: "1-1" }
  ]);
});

test("parser: comments and keepalives are ignored, a block without data dispatches nothing, unknown fields and retry ignored", () => {
  const { evs, p } = collect();
  p.push("retry: 3000\n: " + "x".repeat(2048) + "\n: connected\n\nevent: ping\ndata: {}\n\n");
  p.push(": keepalive\n\nevent: lonely\n\nfoo: bar\nid: 7\n\n");
  assert.deepStrictEqual(evs, [{ event: "ping", data: "{}", id: "" }]);
  p.push("data: x\n\n");
  assert.deepStrictEqual(evs[1], { event: "message", data: "x", id: "7" }, "an id without data still moves the last id; the type resets");
});

test("parser: any chunk boundary gives the same events (inside fields, CRLF split, UTF-8 split mid-character)", () => {
  const stream = "﻿event: contacts.changed\r\ndata: {\"reason\":\"forgotten\",\"n\":\"Zoë ☎\"}\r\n\r\n: keepalive\r\rdata: a\rdata: b\r\r" +
    "event: contacts.synced\ndata: {}\n\n";
  const want = [{ event: "contacts.changed", data: "{\"reason\":\"forgotten\",\"n\":\"Zoë ☎\"}", id: "" },
    { event: "message", data: "a\nb", id: "" }, { event: "contacts.synced", data: "{}", id: "" }];
  const bytes = te.encode(stream);
  for (let cut = 1; cut < bytes.length; cut++) {
    const { evs, p } = collect();
    p.push(bytes.slice(0, cut)); p.push(bytes.slice(cut));
    assert.deepStrictEqual(evs, want, "cut at " + cut);
  }
  const { evs, p } = collect();
  for (const b of bytes) { p.push(new Uint8Array([b])); }
  assert.deepStrictEqual(evs, want, "one byte at a time");
  const s = collect();
  for (const ch of stream) { s.p.push(ch); }
  assert.deepStrictEqual(s.evs, want, "string chunks too");
});

test("parser: a CR ending one chunk and an LF starting the next is one line end, not a blank line", () => {
  const { evs, p } = collect();
  p.push("data: a\r"); p.push("\ndata: b\r"); p.push("\n\r"); p.push("\n");
  assert.deepStrictEqual(evs, [{ event: "message", data: "a\nb", id: "" }]);
});

test("parser: an unterminated block at the end of the stream is dropped", () => {
  const { evs, p } = collect();
  p.push("event: contacts.synced\ndata: {}\n");
  p.end();
  assert.deepStrictEqual(evs, []);
});

test("backoff: doubles from 1 s, capped at 60 s, jitter within [0.5, 1) of the step", () => {
  const lo = (n) => L.backoff(n, {}, () => 0), hi = (n) => L.backoff(n, {}, () => 0.999999);
  assert.deepStrictEqual([0, 1, 2, 3, 4, 5, 6, 7, 20, 1000].map(lo), [500, 1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000, 30000]);
  assert.deepStrictEqual([0, 1, 2, 5, 6, 50].map(hi), [1000, 2000, 4000, 32000, 60000, 60000]);
  for (let n = 0; n < 30; n++) { const d = L.backoff(n); assert.ok(d >= 500 && d <= 60000, n + ": " + d); }
  assert.strictEqual(L.backoff(3, { baseMs: 10, capMs: 50 }, () => 0.999999), 50);
});

// Timers for start(): the reconnect waits are recorded and run at once; the idle watchdog uses a real (long) timer.
function timers(idleMs) {
  const waits = [];
  return {
    waits, idleMs,
    setTimeout: (fn, ms) => { if (ms === idleMs) { return setTimeout(fn, ms); } waits.push(ms); return setTimeout(fn, 0); },
    clearTimeout: (t) => clearTimeout(t)
  };
}
const res = (chunks, signal, hold) => ({ ok: true, status: 200, body: streamFrom(chunks, { hold, signal }) });

test("start: events reach onEvent; a closed stream reconnects with growing delays; stop() aborts and ends", async () => {
  const t = timers(60000), evs = [], connects = [];
  let n = 0, live = null, lastSignal = null;
  const open = async (signal) => {
    n++; lastSignal = signal;
    if (n <= 3) { throw { kind: "network", message: "x" }; }
    if (n === 4) { return res(["event: contacts.synced\nda", "ta: {}\n\n"], signal, false); }   // ends at once
    return res(["event: contacts.changed\ndata: {\"reason\":\"forgotten\"}\n\n"], signal, true);  // held open
  };
  live = L.start({ open, onEvent: (e) => evs.push(e.event), onConnect: (c) => connects.push(c), random: () => 0, idleMs: t.idleMs,
    setTimeout: t.setTimeout, clearTimeout: t.clearTimeout });
  while (evs.length < 2) { await new Promise((ok) => setTimeout(ok, 2)); }
  assert.deepStrictEqual(evs, ["contacts.synced", "contacts.changed"]);
  assert.deepStrictEqual(t.waits, [500, 1000, 2000, 4000], "three failures and a short-lived stream back off further each time");
  assert.deepStrictEqual(connects, [1, 2]);
  live.stop();
  await live.done;
  assert.strictEqual(lastSignal.aborted, true, "the open fetch is aborted");
  assert.strictEqual(n, 5, "no reconnect after stop");
  assert.strictEqual(live.stopped(), true);
});

test("start: a connection that stayed up resets the backoff", async () => {
  const t = timers(60000);
  let n = 0, clock = 0, live;
  const open = async (signal) => {
    n++;
    if (n === 1) { throw { kind: "network" }; }
    if (n === 2) { return res([], signal, false); }     // lives 31 s (onConnect moves the clock)
    if (n === 3) { live.stop(); }
    return res([], signal, false);
  };
  live = L.start({ open, random: () => 0, idleMs: t.idleMs, setTimeout: t.setTimeout, clearTimeout: t.clearTimeout, now: () => clock,
    onConnect: (c) => { if (c === 1) { clock += 31000; } } });
  await live.done;
  assert.deepStrictEqual(t.waits, [500, 500]);
});

test("start: 401 or 403 extension_token_route_not_allowed (or an old server's 404) = live updates unavailable, no retry", async () => {
  for (const err of [{ kind: "api", status: 403, code: "extension_token_route_not_allowed" }, { kind: "auth", status: 401, code: "unauthorized" },
    { kind: "rebind", status: 401, code: "key_proof_invalid" }, { kind: "api", status: 404, code: "404" }, { kind: "setup" }]) {
    const t = timers(60000), off = [];
    let n = 0;
    const live = L.start({ open: async () => { n++; throw err; }, onUnavailable: (e) => off.push(e), idleMs: t.idleMs, setTimeout: t.setTimeout, clearTimeout: t.clearTimeout });
    await live.done;
    assert.strictEqual(n, 1, JSON.stringify(err)); assert.deepStrictEqual(off, [err]); assert.deepStrictEqual(t.waits, []);
  }
  const t = timers(60000);
  let n = 0, live;
  live = L.start({ open: async () => { n++; if (n === 3) { live.stop(); } throw { kind: "api", status: 429, code: "too_many_streams" }; },
    idleMs: t.idleMs, setTimeout: t.setTimeout, clearTimeout: t.clearTimeout, random: () => 0 });
  await live.done;
  assert.ok(n >= 3, "429 and other errors are retried");
});

test("start: stop() during a reconnect wait ends at once", async () => {
  let live;
  live = L.start({ open: async () => { throw { kind: "network" }; }, baseMs: 3600e3 });
  await new Promise((ok) => setTimeout(ok, 5));
  const t0 = Date.now();
  live.stop(); live.stop();
  await live.done;
  assert.ok(Date.now() - t0 < 1000);
});

test("start: a stream silent for idleMs (no keepalive) is aborted and reopened", async () => {
  const signals = [];
  let live;
  live = L.start({ open: async (signal) => { signals.push(signal); if (signals.length === 2) { setTimeout(() => live.stop(), 5); } return res([": hi\n"], signal, true); },
    idleMs: 30, baseMs: 1, random: () => 0 });
  await live.done;
  assert.strictEqual(signals.length, 2);
  assert.ok(signals[0].aborted && signals[1].aborted);
});

// ---- client.openEvents: GET /api/v1/events with the key proof, errors mapped, no token drop ----
const C = require("../src/client.js");
const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
C.useKeystore(KS);

test("openEvents: signed GET /api/v1/events (Accept text/event-stream, signal, no cookies); 403/401 do not drop the token", async () => {
  const k = await KS.newKey();
  Object.assign(local, { server: "https://sms.example.com", token: "smsgw_e", token_id: "t1", bound: true, thumbprint: k.thumbprint });
  const seen = [];
  let answer = (signal) => res(["event: contacts.synced\ndata: {}\n\n"], signal, false);
  globalThis.fetch = async (url, init) => { seen.push({ url, init }); return answer(init.signal); };
  const ac = new AbortController();
  const r = await C.openEvents(ac.signal);
  assert.ok(r.body);
  const s = seen[0], h = s.init.headers;
  assert.strictEqual(s.url, "https://sms.example.com/api/v1/events");
  assert.strictEqual(s.init.method, "GET"); assert.strictEqual(s.init.credentials, "omit"); assert.strictEqual(s.init.signal, ac.signal);
  assert.strictEqual(h.Accept, "text/event-stream"); assert.strictEqual(h.Authorization, "Bearer smsgw_e");
  assert.ok(await verifyProof(k.publicRaw, "GET", "/api/v1/events", "", { "X-Key-Timestamp": h["X-Key-Timestamp"], "X-Key-Signature": h["X-Key-Signature"] }));
  answer = () => ({ ok: false, status: 403, json: async () => ({ error: "extension_token_route_not_allowed" }) });
  await assert.rejects(C.openEvents(ac.signal), (e) => e.status === 403 && e.code === "extension_token_route_not_allowed" && L.unavailable(e));
  answer = () => ({ ok: false, status: 401, json: async () => ({ error: "unauthorized" }) });
  await assert.rejects(C.openEvents(ac.signal), (e) => e.status === 401 && L.unavailable(e));
  answer = () => ({ ok: false, status: 401, json: async () => ({ error: "key_proof_invalid" }) });
  await assert.rejects(C.openEvents(ac.signal), (e) => e.kind === "rebind" && L.unavailable(e));
  assert.strictEqual(local.token, "smsgw_e", "the stream never drops the token: the normal requests decide");
  globalThis.fetch = async (url, init) => { throw new DOMException("aborted", "AbortError"); };
  const gone = new AbortController(); gone.abort();
  await assert.rejects(C.openEvents(gone.signal), (e) => e.kind === "aborted" && !L.unavailable(e));
});

test("live + client end to end: events from a held stream, then stop() on popup close aborts the fetch", async () => {
  let sig = null;
  globalThis.fetch = async (url, init) => { sig = init.signal; return res(["event: contacts.changed\ndata: {\"reason\":\"forgotten\"}\n\n"], init.signal, true); };
  const evs = [];
  const live = L.start({ open: C.openEvents, onEvent: (e) => evs.push([e.event, JSON.parse(e.data).reason]) });
  while (!evs.length) { await new Promise((ok) => setTimeout(ok, 2)); }
  assert.deepStrictEqual(evs, [["contacts.changed", "forgotten"]]);
  live.stop();
  await live.done;
  assert.strictEqual(sig.aborted, true);
});
