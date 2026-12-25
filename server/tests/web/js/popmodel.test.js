const test = require("node:test");
const assert = require("node:assert");
const P = require("../../../smsgw/web/static/popmodel.js");

const VP = { w: 1280, h: 800 }, SZ = { w: 352, h: 200 };
const inside = (p, size, vp) => p.left >= 8 && p.top >= 8 && p.left + Math.min(size.w, vp.w - 16) <= vp.w - 8 && p.top + Math.min(size.h, p.maxHeight) <= vp.h - 8;

test("a pointer anchor puts the popover's corner just under the pointer, so it contains the point", () => {
  const p = P.place(P.anchorFrom({ x: 400, y: 300 }), SZ, VP);
  assert.strictEqual(p.mode, "pop");
  assert.ok(p.left <= 400 && 400 <= p.left + p.width && p.top <= 300 && 300 <= p.top + SZ.h);
});
test("near the right and bottom edges it flips left / above and stays inside the viewport", () => {
  const p = P.place(P.anchorFrom({ x: 1270, y: 790 }), SZ, VP);
  assert.ok(inside(p, SZ, VP));
  assert.ok(p.left < 1270 && p.left + p.width >= 1270 - 1 && p.top < 790 && p.top + SZ.h >= 790 - 1, JSON.stringify(p));
});
test("a corner click is clamped, a too tall popover gets a maxHeight", () => {
  const tall = { w: 352, h: 2000 }, p = P.place(P.anchorFrom({ x: 0, y: 0 }), tall, VP);
  assert.strictEqual(p.left, 8); assert.strictEqual(p.top, 8); assert.strictEqual(p.maxHeight, 784);
});
test("a keyboard anchor sits below the rect, above it when there is no room", () => {
  const rect = { left: 100, top: 100, right: 300, bottom: 140 };
  const a = P.place(P.anchorFrom({ rect, via: "key" }), SZ, VP);
  assert.strictEqual(a.left, 100); assert.ok(a.top >= 140);
  const low = { left: 100, top: 740, right: 300, bottom: 780 };
  const b = P.place(P.anchorFrom({ rect: low, via: "key" }), SZ, VP);
  assert.ok(b.top + SZ.h <= 740 && inside(b, SZ, VP));
});
test("an anchor without a pointer is a keyboard anchor", () => {
  assert.strictEqual(P.anchorFrom({ rect: { left: 1, top: 2, right: 3, bottom: 4 } }).via, "key");
  assert.strictEqual(P.anchorFrom({}).via, "key");
  assert.strictEqual(P.anchorFrom({ x: 5, y: 6, via: "touch" }).via, "touch");
});
test("up to 600px wide is a bottom sheet, 601 is a popover", () => {
  assert.strictEqual(P.place(P.anchorFrom({ x: 5, y: 5 }), SZ, { w: 375, h: 667 }).mode, "sheet");
  assert.strictEqual(P.place(P.anchorFrom({ x: 5, y: 5 }), SZ, { w: 600, h: 800 }).mode, "sheet");
  assert.strictEqual(P.place(P.anchorFrom({ x: 5, y: 5 }), SZ, { w: 601, h: 800 }).mode, "pop");
});
test("a narrow-but-not-sheet viewport shrinks the width to fit", () => {
  const p = P.place(P.anchorFrom({ x: 300, y: 100 }), { w: 400, h: 150 }, { w: 620, h: 700 });
  assert.ok(p.width <= 604 && p.left >= 8 && p.left + p.width <= 612);
});
