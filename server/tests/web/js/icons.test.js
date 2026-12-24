const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const I = require(path.join(__dirname, "../../../smsgw/web/static/icons.js"));

test("icon names are unique i- ids and include the required set", () => {
  assert.strictEqual(new Set(I.ICON_NAMES).size, I.ICON_NAMES.length);
  const need = ["check", "x", "refresh", "trash", "copy", "upload", "download", "eye", "edit", "plus", "key", "send", "arrow-left", "arrow-right", "play", "unlink", "ban", "user-check", "user-x", "mail", "qr", "log-out", "settings", "shield", "sun", "moon", "monitor", "external-link", "search", "filter", "info", "warning", "spinner", "google"];
  // Task 35: one glyph per meaning (no overloads) and the setup-status icons
  for (const n of ["shield-off", "pause", "zap", "activity", "unlock", "star", "eye-off", "circle-check", "circle-x", "circle-dashed"]) { assert.ok(I.hasIcon(n), n); }
  for (const n of need) { assert.ok(I.hasIcon(n), n); assert.strictEqual(I.href(n), "#i-" + n); }
  assert.strictEqual(I.hasIcon("nope"), false);
  assert.throws(() => I.href("nope"), /unknown icon/);
});

test("buttonSpec requires a specific accessible name and a known icon", () => {
  assert.throws(() => I.buttonSpec({ icon: "check" }), /label/);
  assert.throws(() => I.buttonSpec({ icon: "check", label: "  " }), /label/);
  assert.throws(() => I.buttonSpec({ label: "Do it" }), /icon/);
  assert.throws(() => I.buttonSpec({ icon: "zzz", label: "Do it" }), /unknown icon/);
  assert.throws(() => I.buttonSpec({ icon: "check", label: "Do it", kind: "weird" }), /kind/);
  const s = I.buttonSpec({ icon: "trash", label: "Delete webhook", kind: "danger", id: "x" });
  assert.strictEqual(s.attrs["aria-label"], "Delete webhook");
  assert.strictEqual(s.attrs.title, "Delete webhook");
  assert.strictEqual(s.attrs["data-tip"], "Delete webhook");
  assert.strictEqual(s.attrs.type, "button");
  assert.strictEqual(s.attrs.id, "x");
  assert.match(s.className, /\bicon-btn\b/); assert.match(s.className, /\bkind-danger\b/);
  assert.strictEqual(s.text, "");
  assert.strictEqual(s.icon, "trash");
});

test("buttonSpec with visible text keeps the label as the accessible name", () => {
  const s = I.buttonSpec({ icon: "key", label: "Reset key", text: "Reset key", kind: "danger-solid" });
  assert.match(s.className, /\bhas-text\b"?|has-text/);
  assert.strictEqual(s.text, "Reset key");
});

test("busy spec swaps in the spinner and sets aria-busy", () => {
  assert.deepStrictEqual(I.busySpec(true, "check"), { icon: "spinner", ariaBusy: "true", disabled: true, announce: "" });
  assert.deepStrictEqual(I.busySpec(false, "check"), { icon: "check", ariaBusy: null, disabled: false, announce: "" });
  // Task 35: the words of a busy state go to an aria-live region, not only aria-busy
  assert.strictEqual(I.busySpec(true, "check", "Confirming your email address").announce, "Confirming your email address");
  assert.strictEqual(I.busySpec(false, "check", "Confirming your email address").announce, "");
});

// Task 35: the tooltip is a body-level portal (position: fixed) so a scrolling .scroll table wrapper can never clip it.
const VP = { w: 375, h: 800 };
const inside = (p, tip, vp) => p.left >= 0 && p.top >= 0 && p.left + tip.w <= vp.w && p.top + tip.h <= vp.h;
test("tooltip position: centred above the button when there is room", () => {
  const tip = { w: 120, h: 30 };
  const p = I.tipPosition({ left: 168, right: 208, top: 300, bottom: 340 }, tip, VP);
  assert.strictEqual(p.side, "above"); assert.strictEqual(p.left, 188 - 60); assert.strictEqual(p.top, 300 - 6 - 30);
  assert.ok(inside(p, tip, VP));
});
test("tooltip position: clamped at the left and right viewport edges (375 px)", () => {
  const tip = { w: 224, h: 40 };
  let p = I.tipPosition({ left: 4, right: 44, top: 300, bottom: 340 }, tip, VP);
  assert.strictEqual(p.left, 8); assert.ok(inside(p, tip, VP));
  p = I.tipPosition({ left: 331, right: 371, top: 300, bottom: 340 }, tip, VP);
  assert.strictEqual(p.left, 375 - 224 - 8); assert.ok(inside(p, tip, VP));
});
test("tooltip position: flips below near the top of the viewport (first table row under a sticky header)", () => {
  const tip = { w: 150, h: 30 };
  const p = I.tipPosition({ left: 100, right: 140, top: 10, bottom: 50 }, tip, VP);
  assert.strictEqual(p.side, "below"); assert.strictEqual(p.top, 56); assert.ok(inside(p, tip, VP));
});
test("tooltip position: a one-row table is no problem because the bubble ignores the scroll wrapper (viewport only)", () => {
  const tip = { w: 200, h: 40 };
  const p = I.tipPosition({ left: 300, right: 340, top: 120, bottom: 160 }, tip, VP);   // row 120..160, wrapper would end at 160
  assert.strictEqual(p.side, "above"); assert.ok(inside(p, tip, VP));
});
test("tooltip position: no room above or below goes to the side and stays inside", () => {
  const tip = { w: 100, h: 40 }, vp = { w: 375, h: 60 };
  let p = I.tipPosition({ left: 20, right: 60, top: 10, bottom: 50 }, tip, vp);
  assert.strictEqual(p.side, "right"); assert.strictEqual(p.left, 66); assert.ok(inside(p, tip, vp));
  p = I.tipPosition({ left: 320, right: 360, top: 10, bottom: 50 }, tip, vp);
  assert.strictEqual(p.side, "left"); assert.strictEqual(p.left, 320 - 6 - 100); assert.ok(inside(p, tip, vp));
});
test("tooltip position: never leaves the viewport for any button position", () => {
  const tip = { w: 224, h: 44 };
  for (let x = 0; x <= 335; x += 23) for (let y = 0; y <= 760; y += 37) {
    const p = I.tipPosition({ left: x, right: x + 40, top: y, bottom: y + 40 }, tip, VP);
    assert.ok(inside(p, tip, VP), JSON.stringify([x, y, p]));
  }
});

// Task 38: tooltip visibility state machine (WCAG 1.4.13 dismissible / hoverable / persistent; no bubble after a click).
const run = (...evs) => evs.reduce((s, e) => I.tipReduce(s, e), I.tipInit());
const A = { id: "a" }, B = { id: "b" };
test("tip: hover shows, leaving keeps it through the grace period, then the timer hides it", () => {
  let s = run({ type: "enter", node: A });
  assert.strictEqual(s.visible, true);
  s = I.tipReduce(s, { type: "leave" });
  assert.strictEqual(s.visible, true); assert.strictEqual(s.pending, true);
  s = I.tipReduce(s, { type: "timer" });
  assert.strictEqual(s.visible, false); assert.strictEqual(s.target, null);
});
test("tip: the pointer moving onto the bubble within the grace period keeps it (hoverable)", () => {
  let s = run({ type: "enter", node: A }, { type: "leave" }, { type: "enter" });
  assert.strictEqual(s.visible, true); assert.strictEqual(s.target, A);
  s = I.tipReduce(s, { type: "timer" });
  assert.strictEqual(s.visible, true);                             // a stale timer cannot hide a hovered bubble
  s = I.tipReduce(I.tipReduce(s, { type: "leave" }), { type: "timer" });
  assert.strictEqual(s.visible, false);
});
test("tip: a click hides it and it stays hidden while the pointer is still on the button", () => {
  let s = run({ type: "enter", node: A }, { type: "click" });
  assert.strictEqual(s.visible, false);
  s = I.tipReduce(s, { type: "enter", node: A });                  // pointer jiggles over the button's icon
  assert.strictEqual(s.visible, false);
  s = I.tipReduce(I.tipReduce(s, { type: "leave" }), { type: "enter", node: A });
  assert.strictEqual(s.visible, true);                             // leaving and returning re-arms it
});
test("tip: mouse-click focus (not :focus-visible) never pins the bubble; keyboard focus does", () => {
  let s = run({ type: "enter", node: A }, { type: "focus", node: A, visible: false }, { type: "leave" }, { type: "timer" });
  assert.strictEqual(s.visible, false);
  s = run({ type: "focus", node: A, visible: true });
  assert.strictEqual(s.visible, true);
  s = I.tipReduce(I.tipReduce(s, { type: "enter", node: A }), { type: "leave" });
  assert.strictEqual(s.visible, true);                             // keyboard focus keeps it after the pointer leaves
  assert.strictEqual(I.tipReduce(s, { type: "blur" }).visible, false);
});
test("tip: Escape dismisses it until focus or pointer leaves", () => {
  let s = run({ type: "focus", node: A, visible: true }, { type: "escape" });
  assert.strictEqual(s.visible, false);
  assert.strictEqual(I.tipReduce(s, { type: "focus", node: A, visible: true }).visible, false);   // same focus, still dismissed
  s = I.tipReduce(I.tipReduce(s, { type: "blur" }), { type: "focus", node: A, visible: true });
  assert.strictEqual(s.visible, true);
});
test("tip: a removed trigger (re-rendered table) hides it and resets", () => {
  const s = run({ type: "enter", node: A }, { type: "gone" });
  assert.deepStrictEqual(s, I.tipInit());
});
test("tip: moving to another button switches target; unknown events change nothing", () => {
  let s = run({ type: "enter", node: A }, { type: "leave" }, { type: "enter", node: B });
  assert.strictEqual(s.target, B); assert.strictEqual(s.visible, true);
  assert.deepStrictEqual(I.tipReduce(s, { type: "nope" }), s);
  assert.strictEqual(I.TIP_GRACE_MS > 50 && I.TIP_GRACE_MS < 500, true);
});

// Task 39: a trigger re-rendered by a live update or a poll leaves the page WITHOUT any pointer/focus/scroll event; the glue
// asks tipDetached on every DOM mutation, so neither the bubble nor a pending grace timer nor the "dismissed" memory keeps
// pointing at a detached node.
test("tip: tipDetached spots a visible, pending or dismissed trigger that left the document", () => {
  const live = { isConnected: true }, dead = { isConnected: false };
  assert.strictEqual(I.tipDetached(I.tipInit()), false);
  assert.strictEqual(I.tipDetached(run({ type: "enter", node: live })), false);
  assert.strictEqual(I.tipDetached(run({ type: "enter", node: dead })), true);                       // bubble showing
  assert.strictEqual(I.tipDetached(run({ type: "enter", node: dead }, { type: "leave" })), true);    // grace timer pending
  assert.strictEqual(I.tipDetached(run({ type: "focus", node: dead, visible: true }, { type: "escape" })), true);  // dismissed
  assert.strictEqual(I.tipDetached(run({ type: "enter", node: { id: "token" } })), false);           // non-DOM test tokens
  const after = I.tipReduce(run({ type: "enter", node: dead }, { type: "leave" }), { type: "gone" });
  assert.deepStrictEqual(after, I.tipInit());
  assert.strictEqual(I.tipDetached(after), false);
});
