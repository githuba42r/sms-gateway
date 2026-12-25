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

test("contactsPage(): one page, the cursor, If-None-Match when an ETag is given, a 304 passes through", async () => {
  const { fakeIndexedDB, fakeStorage } = require("./fakes.js");
  const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
  const store = { server: "https://sms.example.com", token: "tok", bound: true, thumbprint: (await KS.newKey()).thumbprint };
  globalThis.self = { chrome: { storage: fakeStorage(store, {}) } };
  delete require.cache[require.resolve("../src/client.js")];
  const C = require("../src/client.js");
  C.useKeystore(KS);
  const seen = [];
  globalThis.fetch = async (url, init) => {
    seen.push({ url, init });
    const inm = init.headers["If-None-Match"];
    const headers = { get: (h) => (h === "ETag" ? '"e1"' : null) };
    if (inm === '"e1"') { return { ok: false, status: 304, headers, json: async () => { throw new Error("no body"); } }; }
    return { ok: true, status: 200, headers, json: async () => ({ contacts: [{ name: "A", numbers: [{ number: "+61400000001" }] }], next_cursor: "c/1" }) };
  };
  const a = await C.contactsPage("", null);
  assert.strictEqual(a.status, 200); assert.strictEqual(a.etag, '"e1"'); assert.strictEqual(a.data.next_cursor, "c/1");
  assert.ok(seen[0].url.endsWith("/api/v1/contacts?limit=1000"));
  assert.ok(!("If-None-Match" in seen[0].init.headers));
  assert.strictEqual(seen[0].init.cache, "no-store");
  const b = await C.contactsPage("c/1", '"e1"');
  assert.deepStrictEqual(b, { status: 304, etag: '"e1"', data: null });
  assert.ok(seen[1].url.endsWith("/api/v1/contacts?limit=1000&cursor=c%2F1"));
  assert.ok(seen[1].init.headers["X-Key-Signature"], "conditional requests carry the key proof too");
});
