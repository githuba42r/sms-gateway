const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const T = require(path.join(__dirname, "../../../smsgw/web/static/tokentabs.js"));

test("two tabs, ids and the remembered choice", () => {
  assert.deepStrictEqual(T.TABS.map((t) => t.label), ["API tokens", "Extension tokens"]);
  assert.strictEqual(T.tabId("api"), "tab-tokens-api");
  assert.strictEqual(T.panelId("extension"), "panel-tokens-extension");
  assert.strictEqual(T.initialTab("extension"), "extension");
  for (const bad of [null, undefined, "", "admin", 5]) { assert.strictEqual(T.initialTab(bad), "api"); }
});

test("keyboard: arrows wrap, Home/End jump, other keys are not ours", () => {
  assert.strictEqual(T.nextTab("api", "ArrowRight"), "extension");
  assert.strictEqual(T.nextTab("extension", "ArrowRight"), "api");
  assert.strictEqual(T.nextTab("api", "ArrowLeft"), "extension");
  assert.strictEqual(T.nextTab("extension", "Home"), "api");
  assert.strictEqual(T.nextTab("api", "End"), "extension");
  assert.strictEqual(T.nextTab("api", "Enter"), null);
  assert.strictEqual(T.nextTab("nope", "ArrowRight"), null);
});

test("viewModel: one selected tab, roving tabindex, the other panel hidden", () => {
  assert.deepStrictEqual(T.viewModel("extension").map((v) => [v.id, v.selected, v.tabindex, v.panelHidden]),
    [["api", false, -1, true], ["extension", true, 0, false]]);
  assert.strictEqual(T.viewModel("bogus")[0].selected, true);
});

test("rows: live tokens of one kind only (revoked tokens are listed in neither tab)", () => {
  const all = [{ id: "1", kind: "api" }, { id: "2", kind: "extension", bound: true }, { id: "3", kind: "api", revoked: true },
               { id: "4", kind: "extension", revoked: true }, { id: "5" }];
  assert.deepStrictEqual(T.rows(all, "api").map((t) => t.id), ["1", "5"]);
  assert.deepStrictEqual(T.rows(all, "extension").map((t) => t.id), ["2"]);
  assert.deepStrictEqual(T.rows(null, "api"), []);
});

test("badge: tied to a browser with the key thumbprint prefix", () => {
  assert.deepStrictEqual(T.badge({ bound: true, key_thumbprint: "abcdefghijklmnop" }), { text: "Tied to a browser", detail: "key abcdefgh" });
  assert.strictEqual(T.badge({ bound: false }), null);
});

test("storage: blocked or throwing localStorage falls back to the first tab and never throws", () => {
  const thrower = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
  assert.strictEqual(T.load(thrower), "api");
  assert.doesNotThrow(() => T.save(thrower, "extension"));
  const mem = {}, store = { getItem: (k) => mem[k] || null, setItem: (k, v) => { mem[k] = v; } };
  T.save(store, "extension");
  assert.strictEqual(T.load(store), "extension");
  T.save(store, "evil");
  assert.strictEqual(mem[T.STORE_KEY], "extension");
  assert.strictEqual(T.load(null), "api");
});
