const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { reconcile } = require(path.join(__dirname, "../../../smsgw/web/static/threadmerge.js"));

const P = (text, createdMs) => ({ text, createdMs });
const M = (body, ts_ms, direction = "out") => ({ direction, body, ts_ms });

test("synced out message removes its pending bubble", () => {
  const r = reconcile([P("hi", 1000)], [M("hi", 1500)]);
  assert.strictEqual(r.pending.length, 0);
  assert.strictEqual(r.matched.length, 1);
});

test("incoming message with same text never matches", () => {
  const r = reconcile([P("hi", 1000)], [M("hi", 1500, "in")]);
  assert.strictEqual(r.pending.length, 1);
});

test("different body does not match", () => {
  assert.strictEqual(reconcile([P("hi", 1000)], [M("ho", 1500)]).pending.length, 1);
});

test("a message older than the send (beyond slack) does not match", () => {
  assert.strictEqual(reconcile([P("hi", 1000000)], [M("hi", 1000)]).pending.length, 1);
  assert.strictEqual(reconcile([P("hi", 1000000)], [M("hi", 1000000 - 60000)]).pending.length, 0);   // within clock-skew slack
});

test("duplicate sends: each synced message consumes exactly one pending", () => {
  const p = [P("ok", 1000), P("ok", 2000)];
  const r1 = reconcile(p, [M("ok", 2500)]);
  assert.strictEqual(r1.pending.length, 1);
  const r2 = reconcile(r1.pending, [M("ok", 3000)]);
  assert.strictEqual(r2.pending.length, 0);
});

test("does not mutate the input array", () => {
  const p = [P("hi", 1000)];
  reconcile(p, [M("hi", 1500)]);
  assert.strictEqual(p.length, 1);
});
