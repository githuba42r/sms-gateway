const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const M = require(path.join(__dirname, "../../../smsgw/web/static/threadmodel.js"));

const job = (o) => Object.assign({ id: "j1", job_id: "j1", direction: "out", state: "queued", ts_ms: 1000,
  segments_total: 0, segments_sent: 0, segments_delivered: 0, segments_failed: 0, failure_reason: null }, o);

test("status text and icon per state", () => {
  const s = (o) => M.statusInfo(job(o));
  assert.deepStrictEqual([s({}).label, s({}).icon], ["Queued", "circle-dashed"]);
  assert.strictEqual(s({ state: "leased" }).label, "Sending");
  assert.strictEqual(s({ state: "sent" }).label, "Sent");
  assert.strictEqual(s({ state: "delivered" }).label, "Delivered");
  assert.strictEqual(s({ state: "delivered" }).icon, "circle-check");
  assert.strictEqual(s({ state: "expired" }).label, "Expired");
  assert.match(s({ state: "unknown" }).label, /^Unknown/);
  assert.strictEqual(s({ state: "failed" }).icon, "circle-x");
});

test("multipart shows n/N for sent and delivered", () => {
  assert.strictEqual(M.statusInfo(job({ state: "sent", segments_total: 3, segments_sent: 3 })).label, "Sent 3/3");
  assert.strictEqual(M.statusInfo(job({ state: "sent", segments_total: 3, segments_sent: 2, segments_delivered: 1 })).label, "Sent 3/3");
  assert.strictEqual(M.statusInfo(job({ state: "delivered", segments_total: 3, segments_delivered: 3 })).label, "Delivered 3/3");
  assert.strictEqual(M.statusInfo(job({ state: "leased", segments_total: 3, segments_sent: 1 })).label, "Sending 1/3");
  assert.strictEqual(M.statusInfo(job({ state: "delivered", segments_total: 1, segments_delivered: 1 })).label, "Delivered");
});

test("failed shows a readable reason", () => {
  assert.strictEqual(M.statusInfo(job({ state: "failed", failure_reason: "ttl" })).label, "Failed: not sent in time");
  assert.strictEqual(M.statusInfo(job({ state: "failed", failure_reason: "no_service" })).label, "Failed: no service");
  assert.strictEqual(M.statusInfo(job({ state: "failed", failure_reason: "Radio off" })).label, "Failed: Radio off");
  assert.strictEqual(M.statusInfo(job({ state: "failed", failure_reason: null })).label, "Failed");
  assert.strictEqual(M.statusInfo(job({ state: "expired", failure_reason: "ttl" })).label, "Expired: not sent in time");
});

test("an unrecognised state is shown, never hidden", () => {
  assert.strictEqual(M.statusInfo(job({ state: "weird" })).label, "Unknown");
});

test("ordering is (ts_ms, id)", () => {
  const a = { id: "b", ts_ms: 5 }, b = { id: "a", ts_ms: 5 }, c = { id: "z", ts_ms: 1 };
  assert.deepStrictEqual(M.sorted([a, b, c]).map((x) => x.id), ["z", "a", "b"]);
});

test("signature changes when state, segments or reason change", () => {
  const base = M.signature(job({}));
  assert.notStrictEqual(base, M.signature(job({ state: "sent" })));
  assert.notStrictEqual(base, M.signature(job({ segments_sent: 1 })));
  assert.notStrictEqual(base, M.signature(job({ failure_reason: "x" })));
  assert.strictEqual(base, M.signature(job({})));
});

test("active jobs are those that can still change soon", () => {
  const a = (state) => M.isActive(job({ state }));
  assert.ok(a("queued") && a("leased") && a("sent"));
  assert.ok(!a("delivered") && !a("failed") && !a("expired") && !a("unknown"));
  assert.ok(!M.isActive({ id: "m", direction: "in" }) && !M.isActive({ id: "m", direction: "out" }));
  assert.ok(M.hasActive([{ id: "m" }, job({ state: "sent" })]));
  assert.ok(!M.hasActive([job({ state: "delivered" })]));
});

test("css class per kind of entry", () => {
  assert.strictEqual(M.cssClass(job({ state: "failed" })), "msg out job failed");
  assert.strictEqual(M.cssClass(job({ state: "delivered" })), "msg out job delivered");
  assert.strictEqual(M.cssClass({ direction: "in" }), "msg in");
  assert.strictEqual(M.cssClass({ direction: "out" }), "msg out");
});
