const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const I = require(path.join(__dirname, "../../../smsgw/web/static/icons.js"));

test("icon names are unique i- ids and include the required set", () => {
  assert.strictEqual(new Set(I.ICON_NAMES).size, I.ICON_NAMES.length);
  const need = ["check", "x", "refresh", "trash", "copy", "upload", "download", "eye", "edit", "plus", "key", "send", "arrow-left", "arrow-right", "play", "unlink", "ban", "user-check", "user-x", "mail", "qr", "log-out", "settings", "shield", "sun", "moon", "monitor", "external-link", "search", "filter", "info", "warning", "spinner", "google"];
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
  assert.deepStrictEqual(I.busySpec(true, "check"), { icon: "spinner", ariaBusy: "true", disabled: true });
  assert.deepStrictEqual(I.busySpec(false, "check"), { icon: "check", ariaBusy: null, disabled: false });
});

const tip = { w: 224, h: 40 };
test("tooltip placement stays inside the bounds (375 px viewport)", () => {
  const bounds = { left: 0, top: 0, right: 375, bottom: 800 };
  // button near the left edge -> start aligned
  let p = I.tipPlacement({ left: 4, right: 44, top: 300, bottom: 340 }, bounds, tip);
  assert.strictEqual(p.h, "start"); assert.strictEqual(p.v, "above");
  p = I.tipPlacement({ left: 331, right: 371, top: 300, bottom: 340 }, bounds, tip);
  assert.strictEqual(p.h, "end");
  p = I.tipPlacement({ left: 168, right: 208, top: 300, bottom: 340 }, bounds, tip);
  assert.strictEqual(p.h, "center");
  p = I.tipPlacement({ left: 168, right: 208, top: 10, bottom: 50 }, bounds, tip);
  assert.strictEqual(p.v, "below");
  // a scroll container bounds the placement too
  p = I.tipPlacement({ left: 168, right: 208, top: 100, bottom: 140 }, { left: 0, top: 90, right: 375, bottom: 400 }, tip);
  assert.strictEqual(p.v, "below");
});
