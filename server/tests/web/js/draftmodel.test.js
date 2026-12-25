const test = require("node:test");
const assert = require("node:assert");
const D = require("../../../smsgw/web/static/draftmodel.js");

const mk = () => D.create({ isEmpty: (d) => !d.text && !d.chips.length });
const draft = (text, chips) => ({ text: text || "", chips: chips || [] });

test("switch A -> B -> A: each conversation gets back only its own draft and B starts empty", () => {
  const s = mk();
  s.save("A", draft("for Ann", [{ id: "att-1" }]));        // leaving A
  assert.strictEqual(s.take("B"), null);                   // arriving at B: nothing carried over
  s.save("B", draft("", []));                              // leaving B empty: nothing kept
  assert.strictEqual(s.size(), 1);
  const a = s.take("A");                                   // back to A
  assert.deepStrictEqual(a, { text: "for Ann", chips: [{ id: "att-1" }] });
  assert.strictEqual(s.has("A"), false);                   // taken: it is the live draft again
});
test("a send clears only its own draft", () => {
  const s = mk();
  s.save("A", draft("a", [{ id: "1" }])); s.save("B", draft("b", [{ id: "2" }]));
  s.drop("A");
  assert.strictEqual(s.has("A"), false);
  assert.deepStrictEqual(s.take("B").chips, [{ id: "2" }]);
});
test("a draft whose send completed while it was parked is never restored", () => {
  const s = mk();
  const d = draft("x", [{ id: "1" }]);
  s.save("A", d); d.sent = true;
  assert.strictEqual(s.take("A"), null);
  s.save("A", d); assert.strictEqual(s.size(), 0);
});
test("explicit discard returns the draft so its staged ids can be released, and forgets it", () => {
  const s = mk();
  s.save("c1", draft("t", [{ id: "9" }]));
  const gone = s.drop("c1");
  assert.deepStrictEqual(gone.chips, [{ id: "9" }]);
  assert.strictEqual(s.drop("c1"), null);
  assert.strictEqual(s.take("c1"), null);
});
test("closing keeps the draft: save then take returns the very same object", () => {
  const s = mk(); const d = draft("keep", [{ id: "3" }]);
  s.save("c1", d);
  assert.strictEqual(s.take("c1"), d);
});
test("saving an emptied draft removes an older one", () => {
  const s = mk();
  s.save("A", draft("x"));
  s.save("A", draft(""));
  assert.strictEqual(s.size(), 0);
});
test("keys are compared as strings", () => {
  const s = mk(); s.save(5, draft("n")); assert.ok(s.has("5")); assert.ok(s.take(5));
});
test("sameTarget: a draft addressed elsewhere is refused, an unaddressed one is allowed", () => {
  assert.ok(D.sameTarget("+61412", "+61412"));
  assert.ok(!D.sameTarget("+61412", "+61433"));
  assert.ok(D.sameTarget("", "+61433"));
  assert.ok(D.sameTarget(null, "+61433"));
});
