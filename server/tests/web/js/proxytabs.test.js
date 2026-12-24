const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const T = require(path.join(__dirname, "../../../smsgw/web/static/proxytabs.js"));

test("tab order and ids", () => {
  assert.deepStrictEqual(T.TABS.map((t) => t.id), ["nginx", "caddy", "local", "header"]);
  assert.strictEqual(T.panelId("nginx"), "alt-proxy-nginx");
  assert.strictEqual(T.tabId("caddy"), "tab-proxy-caddy");
  assert.strictEqual(T.hashFor("local"), "#alt-proxy-local");
});

test("parseHash: section hash, tab hashes, anything else", () => {
  assert.deepStrictEqual(T.parseHash("#alt-proxy"), { inSection: true, tab: null });
  assert.deepStrictEqual(T.parseHash("#alt-proxy-nginx"), { inSection: true, tab: "nginx" });
  assert.deepStrictEqual(T.parseHash("#alt-proxy-caddy"), { inSection: true, tab: "caddy" });
  assert.deepStrictEqual(T.parseHash("#alt-proxy-local"), { inSection: true, tab: "local" });
  assert.deepStrictEqual(T.parseHash("#alt-proxy-header"), { inSection: true, tab: "header" });
  for (const bad of ["", "#", "#alt-proxy-", "#alt-proxy-apache", "#alt-proxy-nginx2", "#alt-localhost", "#step-5", null, undefined, 5]) {
    assert.deepStrictEqual(T.parseHash(bad), { inSection: false, tab: null }, String(bad));
  }
});

test("initial tab: explicit tab hash wins, else last used, else first", () => {
  assert.strictEqual(T.initialTab("#alt-proxy-caddy", "nginx"), "caddy");
  assert.strictEqual(T.initialTab("#alt-proxy", "local"), "local");
  assert.strictEqual(T.initialTab("#alt-proxy", null), "nginx");
  assert.strictEqual(T.initialTab("#alt-proxy", "bogus"), "nginx");
  assert.strictEqual(T.initialTab("", null), "nginx");
  assert.strictEqual(T.initialTab("#step-5", "caddy"), "caddy");
});

test("keyboard: Left/Right wrap, Home/End, others ignored", () => {
  assert.strictEqual(T.nextTab("nginx", "ArrowRight"), "caddy");
  assert.strictEqual(T.nextTab("header", "ArrowRight"), "nginx");
  assert.strictEqual(T.nextTab("nginx", "ArrowLeft"), "header");
  assert.strictEqual(T.nextTab("caddy", "ArrowLeft"), "nginx");
  assert.strictEqual(T.nextTab("caddy", "Home"), "nginx");
  assert.strictEqual(T.nextTab("caddy", "End"), "header");
  for (const k of ["Enter", " ", "ArrowDown", "Tab", "a"]) { assert.strictEqual(T.nextTab("caddy", k), null, k); }
  assert.strictEqual(T.nextTab("nope", "ArrowRight"), null);
});

test("view model: aria-selected, roving tabindex, hidden panels", () => {
  const v = T.viewModel("caddy");
  assert.strictEqual(v.length, 4);
  const sel = v.filter((x) => x.selected);
  assert.strictEqual(sel.length, 1);
  assert.strictEqual(sel[0].id, "caddy");
  assert.strictEqual(sel[0].tabindex, 0);
  assert.strictEqual(sel[0].panelHidden, false);
  for (const x of v.filter((y) => !y.selected)) { assert.strictEqual(x.tabindex, -1); assert.strictEqual(x.panelHidden, true); }
  assert.strictEqual(T.viewModel("bogus").find((x) => x.selected).id, "nginx");
});

