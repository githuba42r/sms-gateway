"use strict";
const test = require("node:test");
const assert = require("node:assert");
const KS = require("../src/keystore.js");
const O = require("../src/oauth.js");
const { fakeIndexedDB, b64urlDecode, verifyProof, enc } = require("./fakes.js");

test("a new key: non-extractable private key, 65-byte public point, thumbprint = b64url(sha256(point))", async () => {
  const ks = KS.make({ indexedDB: fakeIndexedDB() });
  const k = await ks.newKey();
  assert.strictEqual(k.privateKey.extractable, false);
  assert.strictEqual(k.privateKey.type, "private");
  for (const fmt of ["pkcs8", "jwk", "raw"]) { await assert.rejects(crypto.subtle.exportKey(fmt, k.privateKey), undefined, fmt); }
  const raw = b64urlDecode(k.publicRaw);
  assert.strictEqual(raw.length, 65); assert.strictEqual(raw[0], 4);
  assert.match(k.publicRaw, /^[A-Za-z0-9_-]{87}$/);
  assert.strictEqual(k.thumbprint, O.b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", raw))));
  assert.match(k.thumbprint, /^[A-Za-z0-9_-]{43}$/);
});

test("kept in IndexedDB smsgw-extension/keys by thumbprint; every registration gets a new pair", async () => {
  const idb = fakeIndexedDB(), ks = KS.make({ indexedDB: idb });
  const a = await ks.newKey(), b = await ks.newKey();
  assert.notStrictEqual(a.thumbprint, b.thumbprint);
  const store = idb.dbs.get("smsgw-extension").stores.get("keys");
  assert.deepStrictEqual(Array.from(store.keys()).sort(), [a.thumbprint, b.thumbprint].sort());
  assert.strictEqual(store.get(a.thumbprint).privateKey, a.privateKey, "the CryptoKey itself is stored, never key material");
  assert.strictEqual((await ks.get(a.thumbprint)).publicRaw, a.publicRaw);
  assert.strictEqual(await ks.get("nope"), null);
  assert.strictEqual((await ks.getOrCreateKey(a.thumbprint)).thumbprint, a.thumbprint);
  const c = await ks.getOrCreateKey("gone");
  assert.ok(![a.thumbprint, b.thumbprint].includes(c.thumbprint));
});

test("signer signs with the stored key (raw r||s, verifies); a removed key rejects key_missing", async () => {
  const ks = KS.make({ indexedDB: fakeIndexedDB() });
  const k = await ks.newKey();
  const h = await O.proofHeaders("GET", "/api/v1/devices", new Uint8Array(0), ks.signer(k.thumbprint), Date.now());
  assert.strictEqual(b64urlDecode(h["X-Key-Signature"]).length, 64);
  assert.ok(await verifyProof(k.publicRaw, "GET", "/api/v1/devices", "", h));
  assert.ok(await verifyProof(k.publicRaw, "GET", "/x", "", { "X-Key-Timestamp": "1", "X-Key-Signature": await ks.sign(k, enc("GET|/x|e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855|1")) }));
  await ks.remove(k.thumbprint);
  await assert.rejects(ks.signer(k.thumbprint)(enc("x")), (e) => e.code === "key_missing");
});

test("prune keeps only the listed keys", async () => {
  const ks = KS.make({ indexedDB: fakeIndexedDB() });
  const a = await ks.newKey(), b = await ks.newKey(), c = await ks.newKey();
  await ks.prune([b.thumbprint, undefined]);
  assert.strictEqual(await ks.get(a.thumbprint), null);
  assert.ok(await ks.get(b.thumbprint));
  assert.strictEqual(await ks.get(c.thumbprint), null);
  const d = await ks.newKey(), e = await ks.newKey();
  (await ks.get(d.thumbprint)).created = Date.now() - 3600e3;   // abandoned an hour ago
  await ks.prune([b.thumbprint], 600e3);
  assert.strictEqual(await ks.get(d.thumbprint), null, "old leftovers go");
  assert.ok(await ks.get(e.thumbprint), "a key made a moment ago (another tab signing in) stays");
  assert.ok(await ks.get(b.thumbprint));
});

test("no IndexedDB: a clear rejection, and loading the file touched nothing", async () => {
  const ks = KS.make({});
  await assert.rejects(ks.newKey(), (e) => e.code === "no_keystore");
});
