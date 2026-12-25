const test = require("node:test");
const assert = require("node:assert");
const D = require("../../../smsgw/web/static/dragmodel.js");

test("the payload is one custom type with an opaque key, never the number", () => {
  const keys = D.createKeys(), k = keys.keyFor("+61412345678"), p = D.payload(k);
  assert.strictEqual(p.type, "application/x-smsgw-conversation");
  assert.ok(!/\d{5}/.test(p.data) && !p.data.includes("+"));
  assert.strictEqual(keys.keyFor("+61412345678"), k);               // stable across redraws
  assert.notStrictEqual(keys.keyFor("+61433333333"), k);
  assert.strictEqual(keys.addressFor(k), "+61412345678");
  assert.strictEqual(keys.addressFor("nope"), null);
  assert.strictEqual(keys.addressFor("__proto__"), null);
  keys.prune(["+61433333333"]);
  assert.strictEqual(keys.addressFor(k), null);
});
test("only a drag that carries our type is accepted", () => {
  assert.ok(D.acceptsDrop(["Files", D.MIME]));
  assert.ok(D.acceptsDrop({ contains: (t) => t === D.MIME }));
  assert.ok(!D.acceptsDrop(["text/plain", "text/uri-list"]));
  assert.ok(!D.acceptsDrop(null));
  assert.strictEqual(D.readKey(["text/plain"], () => "x"), null);
  assert.strictEqual(D.readKey([D.MIME], (t) => (t === D.MIME ? "c3" : "")), "c3");
});
test("enable / disable rules", () => {
  assert.ok(D.dragCapable({ hover: true, finePointer: true }));
  assert.ok(!D.dragCapable({ hover: false, finePointer: false }));
  assert.ok(!D.dragCapable({ hover: true, finePointer: false }));
  assert.ok(D.canStart({ onControl: false, confirmOpen: false }));
  assert.ok(!D.canStart({ onControl: true, confirmOpen: false }));
  assert.ok(!D.canStart({ onControl: false, confirmOpen: true }));
  assert.ok(D.canDelete({ count: 3 }));
  assert.ok(!D.canDelete({ count: 0 }));
  assert.ok(!D.canDelete(undefined));
});
test("hit test", () => {
  const r = { left: 10, top: 10, right: 110, bottom: 60 };
  assert.ok(D.hit(r, 10, 10) && D.hit(r, 110, 60) && D.hit(r, 50, 30));
  assert.ok(!D.hit(r, 9, 30) && !D.hit(r, 50, 61));
  assert.ok(D.hit(r, 5, 30, 8));
  assert.ok(!D.hit(null, 1, 1));
});
test("start, enter, drop opens the confirm and announces; the zone hides", () => {
  let s = D.step(D.IDLE, { type: "start", key: "c1", ok: true });
  assert.ok(s.zone && s.announce && s.state.phase === "drag" && !s.confirm);
  s = D.step(s.state, { type: "enter" });
  assert.strictEqual(s.state.phase, "over"); assert.match(s.announce, /Drop to delete/);
  s = D.step(s.state, { type: "drop" });
  assert.strictEqual(s.confirm, "c1"); assert.ok(!s.zone && s.state.phase === "idle");
});
test("a drop never confirms unless it is over the zone, enabled and carrying a key", () => {
  let s = D.step(D.IDLE, { type: "start", key: "c1", ok: true });
  assert.strictEqual(D.step(s.state, { type: "drop" }).confirm, null);          // not entered
  s = D.step(D.step(D.IDLE, { type: "start", key: "c1", ok: false }).state, { type: "enter" });
  assert.match(s.announce, /no messages/);
  assert.strictEqual(D.step(s.state, { type: "drop" }).confirm, null);          // nothing to delete
  assert.strictEqual(D.step(D.IDLE, { type: "drop" }).confirm, null);          // a foreign drop
});
test("leave, Escape / cancel and a dragend without a drop all end quietly with a cancel announcement", () => {
  const over = D.step(D.step(D.IDLE, { type: "start", key: "c1", ok: true }).state, { type: "enter" }).state;
  assert.strictEqual(D.step(over, { type: "leave" }).state.phase, "drag");
  let c = D.step(over, { type: "cancel" });
  assert.deepStrictEqual([c.state.phase, c.confirm, c.zone], ["idle", null, false]); assert.match(c.announce, /Nothing was deleted/);
  c = D.step(over, { type: "end", dropped: false });
  assert.strictEqual(c.confirm, null); assert.match(c.announce, /cancelled/);
  assert.strictEqual(D.step(D.IDLE, { type: "end", dropped: false }).announce, "");
  assert.strictEqual(D.step(D.step(over, { type: "drop" }).state, { type: "end", dropped: true }).announce, "");
});
