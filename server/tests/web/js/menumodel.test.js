const test = require("node:test");
const assert = require("node:assert");
const M = require("../../../smsgw/web/static/menumodel.js");

const items = [{ id: "a", label: "Mark all read", disabled: true }, { id: "b", label: "Delete all" }, { separator: true },
               { id: "c", label: "Delete older than...", submenu: [{ id: "c1", label: "6 months" }] }, { id: "d", label: "Dismiss" }];

test("open keys: ContextMenu and Shift+F10 only", () => {
  assert.ok(M.isOpenKey({ key: "ContextMenu" }));
  assert.ok(M.isOpenKey({ key: "F10", shiftKey: true }));
  assert.ok(!M.isOpenKey({ key: "F10" }));
  assert.ok(!M.isOpenKey({ key: "F10", shiftKey: true, ctrlKey: true }));
  assert.ok(!M.isOpenKey({ key: "ContextMenu", altKey: true }));
  assert.ok(!M.isOpenKey({ key: "Enter" }));
  assert.ok(!M.isOpenKey(null));
});

test("arrow keys skip disabled items and separators and wrap", () => {
  assert.strictEqual(M.move(items, -1, "ArrowDown"), 1);
  assert.strictEqual(M.move(items, -1, "ArrowUp"), 4);
  assert.strictEqual(M.move(items, 1, "ArrowDown"), 3);          // the separator (2) is skipped
  assert.strictEqual(M.move(items, 3, "ArrowUp"), 1);
  assert.strictEqual(M.move(items, 4, "ArrowDown"), 1);          // wraps past the disabled first item
  assert.strictEqual(M.move(items, 1, "ArrowUp"), 4);
  assert.strictEqual(M.move(items, 3, "Home"), 1);
  assert.strictEqual(M.move(items, 1, "End"), 4);
  assert.strictEqual(M.move(items, 3, "x"), 3);
  assert.strictEqual(M.move([], -1, "ArrowDown"), -1);
  assert.strictEqual(M.move([{ id: "z", label: "z", disabled: true }], -1, "ArrowDown"), -1);
});

test("type-ahead finds the next item starting with the letter", () => {
  assert.strictEqual(M.byLetter(items, -1, "d"), 1);
  assert.strictEqual(M.byLetter(items, 1, "d"), 3);
  assert.strictEqual(M.byLetter(items, 3, "d"), 4);
  assert.strictEqual(M.byLetter(items, 4, "d"), 1);
  assert.strictEqual(M.byLetter(items, 1, "m"), -1);              // "Mark all read" is disabled
  assert.strictEqual(M.byLetter(items, 1, "dd"), -1);
});

test("activate: select, submenu, none", () => {
  assert.strictEqual(M.activate(items, 1).type, "select");
  assert.strictEqual(M.activate(items, 0).type, "none");         // disabled
  assert.strictEqual(M.activate(items, 2).type, "none");         // separator
  assert.strictEqual(M.activate(items, 9).type, "none");
  const a = M.activate(items, 3);
  assert.strictEqual(a.type, "submenu");
  assert.strictEqual(a.items[0].id, "c1");
});

const VP = { w: 375, h: 667 };
test("place: below the point when it fits", () => {
  assert.deepStrictEqual(M.place({ x: 20, y: 100 }, { w: 200, h: 150 }, VP), { left: 20, top: 100, maxHeight: 651, width: 200 });
});
test("place: clamped to the right and bottom edges, flips above", () => {
  const p = M.place({ x: 360, y: 600 }, { w: 200, h: 150 }, VP);
  assert.strictEqual(p.left, 375 - 200 - 8);
  assert.strictEqual(p.top, 600 - 150);
});
test("place: alignEnd puts the right edge at x; never leaves the viewport on the left", () => {
  assert.strictEqual(M.place({ x: 300, y: 50 }, { w: 200, h: 100 }, VP, { alignEnd: true }).left, 100);
  assert.strictEqual(M.place({ x: 50, y: 50 }, { w: 200, h: 100 }, VP, { alignEnd: true }).left, 8);
});
test("place: a menu taller than the viewport gets maxHeight and is pinned to the top margin", () => {
  const p = M.place({ x: 10, y: 300 }, { w: 200, h: 900 }, VP);
  assert.strictEqual(p.top, 8);
  assert.strictEqual(p.maxHeight, 667 - 16);
});
test("place: a menu wider than the viewport is narrowed", () => {
  assert.strictEqual(M.place({ x: 0, y: 0 }, { w: 500, h: 50 }, { w: 320, h: 600 }).width, 304);
});
test("place: flips above a button using its height", () => {
  const p = M.place({ x: 100, y: 640 }, { w: 150, h: 120 }, VP, { gap: 4, height: 44 });
  assert.strictEqual(p.top, 640 - 44 - 120);
});

function fake() {
  const timers = []; let id = 0; const fired = [];
  const lp = M.longPress({ set: (f, ms) => { timers.push({ f, ms, id: ++id }); return id; },
    clear: (i) => { const k = timers.findIndex((t) => t.id === i); if (k >= 0) { timers.splice(k, 1); } },
    fire: (x, y) => fired.push([x, y]) });
  return { lp, timers, fired };
}
test("long press fires after 500 ms with the start point", () => {
  const { lp, timers, fired } = fake();
  lp.start(10, 20);
  assert.strictEqual(timers[0].ms, 500);
  assert.ok(lp.armed());
  timers[0].f();
  assert.deepStrictEqual(fired, [[10, 20]]);
  assert.ok(lp.fired());
  lp.reset();
  assert.ok(!lp.fired());
});
test("long press is cancelled by release, by drifting (a scroll) and by a new start", () => {
  let t = fake();
  t.lp.start(0, 0); t.lp.end();
  assert.strictEqual(t.timers.length, 0);
  t = fake();
  t.lp.start(0, 0); t.lp.move(3, 3);
  assert.strictEqual(t.timers.length, 1);                         // within the slop
  t.lp.move(20, 0);
  assert.strictEqual(t.timers.length, 0);
  assert.ok(!t.lp.fired());
  t = fake();
  t.lp.start(0, 0); t.lp.start(5, 5);
  assert.strictEqual(t.timers.length, 1);
});
