const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const N = require(path.join(__dirname, "../../../smsgw/web/static/navmenu.js"));

const run = (...evs) => evs.reduce((s, e) => N.reduce(s, e), N.initial());
const narrow = { type: "collapsed", value: true };

test("starts closed and not collapsed (wide layout: the links are always visible, the toggle is inert)", () => {
  assert.deepStrictEqual(N.initial(), { open: false, collapsed: false, focusToggle: false });
  assert.strictEqual(N.reduce(N.initial(), { type: "toggle" }).open, false);
});

test("breakpoint is the 40rem (640px) mobile breakpoint already used by app.css", () => {
  assert.strictEqual(N.MEDIA, "(max-width: 40rem)");
});

test("toggle opens and closes while collapsed; focus stays on the toggle", () => {
  const s1 = run(narrow, { type: "toggle" });
  assert.deepStrictEqual(s1, { open: true, collapsed: true, focusToggle: false });
  assert.strictEqual(N.reduce(s1, { type: "toggle" }).open, false);
});

test("Escape closes and returns focus to the toggle; Escape while closed is a no-op", () => {
  const s = N.reduce(run(narrow, { type: "toggle" }), { type: "escape" });
  assert.deepStrictEqual(s, { open: false, collapsed: true, focusToggle: true });
  assert.strictEqual(N.reduce(run(narrow), { type: "escape" }).focusToggle, false);
});

test("selecting a destination closes and returns focus to the toggle", () => {
  const s = N.reduce(run(narrow, { type: "toggle" }), { type: "select" });
  assert.deepStrictEqual(s, { open: false, collapsed: true, focusToggle: true });
});

test("outside press and focus leaving the nav close without stealing focus", () => {
  for (const type of ["outside", "focusout"]) {
    const s = N.reduce(run(narrow, { type: "toggle" }), { type });
    assert.deepStrictEqual(s, { open: false, collapsed: true, focusToggle: false }, type);
  }
});

test("focusToggle is transient: the next event clears it", () => {
  const s = run(narrow, { type: "toggle" }, { type: "escape" }, { type: "toggle" });
  assert.deepStrictEqual(s, { open: true, collapsed: true, focusToggle: false });
});

test("resizing past the breakpoint (to wide) closes an open menu", () => {
  const s = N.reduce(run(narrow, { type: "toggle" }), { type: "collapsed", value: false });
  assert.deepStrictEqual(s, { open: false, collapsed: false, focusToggle: false });
});

test("a menu that is not collapsed can never be open", () => {
  for (const type of ["toggle", "select", "outside", "focusout", "escape"]) {
    assert.strictEqual(N.reduce(N.initial(), { type }).open, false, type);
  }
});

test("unknown events and garbage are ignored", () => {
  const s = run(narrow, { type: "toggle" });
  assert.deepStrictEqual(N.reduce(s, { type: "bogus" }), { ...s, focusToggle: false });
  assert.deepStrictEqual(N.reduce(s, null), { ...s, focusToggle: false });
});
