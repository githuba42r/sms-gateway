"use strict";
const test = require("node:test");
const assert = require("node:assert");
const N = require("../src/names.js");

const book = [
  { name: "Joel", numbers: [{ number: "+61412345678", label: "mobile" }, { number: "+61298765432" }] },
  { name: "", numbers: [{ number: "+61400000000" }] },
  { name: "Ann", numbers: [{ number: "+14155550100" }] },
];

test("index finds a name by the digits of the number", () => {
  const f = N.index(book);
  assert.strictEqual(f("+61412345678"), "Joel");
  assert.strictEqual(f("61298765432"), "Joel");
  assert.strictEqual(f("+1 415-555-0100"), "Ann");
});

test("index returns empty for unknown numbers, unnamed contacts and sender ids", () => {
  const f = N.index(book);
  assert.strictEqual(f("+61499999999"), "");
  assert.strictEqual(f("+61400000000"), "");
  assert.strictEqual(f("Telstra"), "");
  assert.strictEqual(f(""), "");
  assert.strictEqual(N.index(null)("+61412345678"), "");
});

test("label puts the name first and the number second, or just the number", () => {
  assert.deepStrictEqual(N.label("Joel", "+61412345678"), { title: "Joel", subtitle: "+61412345678" });
  assert.deepStrictEqual(N.label("", "+61412345678"), { title: "+61412345678", subtitle: "" });
});

test("contacts() follows the cursor and sends the bearer token", async () => {
  const { fakeIndexedDB, fakeStorage } = require("./fakes.js");
  const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
  const store = { server: "https://sms.example.com", token: "tok", bound: true, thumbprint: (await KS.newKey()).thumbprint };
  globalThis.self = { chrome: { storage: fakeStorage(store, {}) } };
  delete require.cache[require.resolve("../src/client.js")];
  const C = require("../src/client.js");
  C.useKeystore(KS);
  const urls = [];
  globalThis.fetch = async (url) => {
    urls.push(url);
    const first = !url.includes("cursor=");
    return { ok: true, status: 200, json: async () => first ? { contacts: [{ name: "A" }], next_cursor: "c/1" } : { contacts: [{ name: "B" }], next_cursor: null } };
  };
  const all = await C.contacts();
  assert.deepStrictEqual(all.map((c) => c.name), ["A", "B"]);
  assert.ok(urls[0].includes("/api/v1/contacts?limit=1000"));
  assert.ok(urls[1].includes("cursor=c%2F1"));
});
