const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const T = require(path.join(__dirname, "../../../smsgw/web/static/theme.js"));

test("cycle order is system -> light -> dark -> system", () => {
  assert.deepStrictEqual(T.MODES, ["system", "light", "dark"]);
  assert.strictEqual(T.next("system"), "light");
  assert.strictEqual(T.next("light"), "dark");
  assert.strictEqual(T.next("dark"), "system");
});

test("invalid stored values fall back to system", () => {
  for (const bad of [null, undefined, "", "Dark", "blue", 3, {}, "light ", "__proto__"]) {
    assert.strictEqual(T.normalize(bad), "system", String(bad));
    assert.strictEqual(T.next(bad), "light");
  }
  assert.strictEqual(T.normalize("dark"), "dark");
});

test("describe: icon shows the CURRENT mode, label names the NEXT one", () => {
  assert.deepStrictEqual(T.describe("system"), { mode: "system", icon: "monitor", next: "light", label: "Switch to light theme", status: "Theme: follows system setting" });
  assert.deepStrictEqual(T.describe("light"), { mode: "light", icon: "sun", next: "dark", label: "Switch to dark theme", status: "Theme: light" });
  assert.deepStrictEqual(T.describe("dark"), { mode: "dark", icon: "moon", next: "system", label: "Switch to system theme", status: "Theme: dark" });
  assert.strictEqual(T.describe("garbage").mode, "system");
});

test("attribute: system removes it, light/dark set it", () => {
  assert.strictEqual(T.attributeFor("system"), null);
  assert.strictEqual(T.attributeFor("light"), "light");
  assert.strictEqual(T.attributeFor("dark"), "dark");
  assert.strictEqual(T.attributeFor("nope"), null);
});

function fakeRoot() {
  const attrs = {};
  return { attrs, setAttribute(k, v) { attrs[k] = v; }, removeAttribute(k) { delete attrs[k]; }, getAttribute(k) { return k in attrs ? attrs[k] : null; } };
}

test("apply sets and removes data-theme", () => {
  const r = fakeRoot();
  T.apply(r, "dark"); assert.strictEqual(r.getAttribute("data-theme"), "dark");
  T.apply(r, "light"); assert.strictEqual(r.getAttribute("data-theme"), "light");
  T.apply(r, "system"); assert.strictEqual(r.getAttribute("data-theme"), null);
  T.apply(r, "bogus"); assert.strictEqual(r.getAttribute("data-theme"), null);
});

test("load/save use smsgw.theme and survive unavailable storage", () => {
  assert.strictEqual(T.KEY, "smsgw.theme");
  const mem = {}; const ok = { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = v; } };
  assert.strictEqual(T.load(ok), "system");
  assert.strictEqual(T.save(ok, "dark"), true);
  assert.strictEqual(mem["smsgw.theme"], "dark");
  assert.strictEqual(T.load(ok), "dark");
  mem["smsgw.theme"] = "<script>"; assert.strictEqual(T.load(ok), "system");
  const boom = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("quota"); } };
  assert.strictEqual(T.load(boom), "system");
  assert.strictEqual(T.save(boom, "dark"), false);
  assert.strictEqual(T.load(null), "system");
  assert.strictEqual(T.save(undefined, "dark"), false);
  const getter = { get getItem() { throw new Error("blocked accessor"); } };
  assert.strictEqual(T.load(getter), "system");
});

test("toggle: cycles, persists, applies; still applies when storage fails", () => {
  const mem = {}; const store = { getItem: (k) => mem[k] || null, setItem: (k, v) => { mem[k] = v; } };
  const r = fakeRoot();
  let res = T.toggle(r, store);
  assert.strictEqual(res.mode, "light"); assert.strictEqual(r.getAttribute("data-theme"), "light"); assert.strictEqual(mem["smsgw.theme"], "light");
  res = T.toggle(r, store); assert.strictEqual(res.mode, "dark");
  res = T.toggle(r, store); assert.strictEqual(res.mode, "system"); assert.strictEqual(r.getAttribute("data-theme"), null);
  const boom = { getItem() { throw new Error("x"); }, setItem() { throw new Error("x"); } };
  const r2 = fakeRoot();
  res = T.toggle(r2, boom); assert.strictEqual(res.mode, "light"); assert.strictEqual(r2.getAttribute("data-theme"), "light"); assert.strictEqual(res.persisted, false);
});

test("meta theme-color per resolved scheme", () => {
  assert.strictEqual(T.themeColor("light", false), T.COLORS.light);
  assert.strictEqual(T.themeColor("dark", false), T.COLORS.dark);
  assert.strictEqual(T.themeColor("system", true), T.COLORS.dark);
  assert.strictEqual(T.themeColor("system", false), T.COLORS.light);
});
