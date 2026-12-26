"use strict";
// client.js with a browser-bound token: proofs on every request, the key_proof_* 401s, the 403 allow-list answers, the token
// exchange (real WebCrypto, fake IndexedDB) and sign out. The phone-approval flow itself is in phone.test.js.
const test = require("node:test");
const assert = require("node:assert");
const { fakeIndexedDB, fakeStorage, scriptFetch, verifyProof } = require("./fakes.js");

const local = {}, session = {};
const R = "urn:smsgw:phone";
globalThis.self = { chrome: { storage: fakeStorage(local, session) } };
const C = require("../src/client.js");
const IDB = fakeIndexedDB();
const KS = require("../src/keystore.js").make({ indexedDB: IDB });
C.useKeystore(KS);
const S = "https://sms.example.com";
const reset = (v) => { for (const k of Object.keys(local)) { delete local[k]; } Object.assign(local, v || {}); };
async function boundCfg() { const k = await KS.newKey(); reset({ server: S, token: "smsgw_b", token_id: "t1", bound: true, thumbprint: k.thumbprint }); return k; }
const hdr = (h) => ({ "X-Key-Timestamp": h["X-Key-Timestamp"], "X-Key-Signature": h["X-Key-Signature"] });

test("a bound config: every request carries a fresh proof over METHOD|path?query|sha256hex(body)|ts", async () => {
  const k = await boundCfg();
  const seen = scriptFetch([[200, { messages: [], conversations: [], devices: [], jobs: [] }]]);
  await C.messages("+61412345678", 50, "c1");
  await C.send("+61412345678", "hi");
  await C.devices();
  const now = Math.floor(Date.now() / 1000);
  for (const s of seen) {
    const u = new URL(s.url), h = s.init.headers;
    assert.strictEqual(h.Authorization, "Bearer smsgw_b");
    assert.ok(Math.abs(Number(h["X-Key-Timestamp"]) - now) <= 2);
    assert.ok(await verifyProof(k.publicRaw, s.init.method, u.pathname + u.search, s.init.body || "", hdr(h)), s.url);
  }
  assert.strictEqual(new URL(seen[0].url).search, "?conversation=%2B61412345678&order=desc&limit=50&after=c1");
  assert.strictEqual(seen[1].init.body, JSON.stringify({ to: "+61412345678", text: "hi" }), "the signed body is the body sent");
  assert.notStrictEqual(seen[1].init.headers["X-Key-Signature"], seen[2].init.headers["X-Key-Signature"]);
});

test("a config without a key binding never makes a request (there are no unbound extension tokens)", async () => {
  for (const cfg of [{ server: S, token: "smsgw_u" }, { server: S, token: "smsgw_u", bound: true }, { server: S, token: "smsgw_u", thumbprint: "x" }, { server: S }]) {
    reset(cfg);
    let called = false; globalThis.fetch = async () => { called = true; };
    await assert.rejects(C.conversations(), (e) => e.kind === "setup", JSON.stringify(cfg));
    assert.ok(!called);
    assert.strictEqual(C.signedIn(cfg), false);
  }
});

test("401 key_proof_skew: a clock message, the token is kept", async () => {
  const k = await boundCfg();
  scriptFetch([[401, { error: "key_proof_skew" }]]);
  await assert.rejects(C.conversations(), (e) => e.kind === "clock" && /clock is off by more than 5 minutes/.test(e.message));
  assert.strictEqual(local.token, "smsgw_b"); assert.ok(await KS.get(k.thumbprint));
});

for (const code of ["key_proof_required", "key_proof_invalid"]) {
  test("401 " + code + ": the token and the key are dropped, the reason says sign in again (not 'session ended')", async () => {
    const k = await boundCfg();
    scriptFetch([[401, { error: code }]]);
    await assert.rejects(C.conversations(), (e) => e.kind === "rebind" && e.message === "This browser's key no longer matches the token. Sign in again.");
    assert.ok(!("token" in local) && !("bound" in local) && !("thumbprint" in local) && local.server === S);
    assert.strictEqual(await KS.get(k.thumbprint), null);
  });
}

test("a bound config whose key is gone: rebind before any request", async () => {
  const k = await boundCfg(); await KS.remove(k.thumbprint);
  let called = false; globalThis.fetch = async () => { called = true; };
  await assert.rejects(C.conversations(), (e) => e.kind === "rebind" && e.code === "key_missing");
  assert.ok(!called); assert.ok(!("token" in local));
});

test("a plain 401 stays kind auth (the popup clears it as before); the allow-list 403s say 'This token cannot do that.'", async () => {
  await boundCfg();
  scriptFetch([[401, { error: "unauthorized" }]]);
  await assert.rejects(C.conversations(), (e) => e.kind === "auth");
  assert.strictEqual(local.token, "smsgw_b", "client.call itself leaves a plain 401 to the caller");
  for (const code of ["extension_token_route_not_allowed", "extension_token_origin"]) {
    scriptFetch([[403, { error: code }]]);
    await assert.rejects(C.conversations(), (e) => e.kind === "api" && e.status === 403 && e.message === "This token cannot do that.");
    assert.strictEqual(local.token, "smsgw_b");
  }
});

test("oauthToken: exact JSON body, proof over POST|/oauth/token, answer checked", async () => {
  const k = await KS.newKey();
  const ok = { access_token: "smsgw_new", token_type: "key-bound", scope: "read send", token_id: "t2", label: "Browser extension (X)", key_thumbprint: k.thumbprint };
  const seen = scriptFetch([[200, ok]]);
  const d = await C.oauthToken(S, { code: "CODE", verifier: "VER", redirectUri: R }, k);
  assert.strictEqual(d.access_token, "smsgw_new");
  assert.strictEqual(seen[0].url, S + "/oauth/token");
  assert.strictEqual(seen[0].init.method, "POST");
  assert.strictEqual(seen[0].init.credentials, "omit");
  assert.strictEqual(seen[0].init.headers["Content-Type"], "application/json");
  assert.ok(!("Authorization" in seen[0].init.headers));
  assert.deepStrictEqual(JSON.parse(seen[0].init.body), { grant_type: "authorization_code", code: "CODE", code_verifier: "VER", redirect_uri: R, client_id: "smsgw-extension", public_key: k.publicRaw });
  assert.ok(await verifyProof(k.publicRaw, "POST", "/oauth/token", seen[0].init.body, hdr(seen[0].init.headers)));
  for (const bad of [{ token_type: "Bearer" }, { key_thumbprint: "other" }, { access_token: "nope" }]) {
    scriptFetch([[200, Object.assign({}, ok, bad)]]);
    await assert.rejects(C.oauthToken(S, { code: "c", verifier: "v", redirectUri: R }, k), (e) => e.code === "invalid_response");
  }
  scriptFetch([[400, { error: "invalid_grant" }]]);
  await assert.rejects(C.oauthToken(S, { code: "c", verifier: "v", redirectUri: R }, k), (e) => e.code === "invalid_grant" && /not accepted/.test(e.message));
  scriptFetch([[429, { error: "rate_limited" }, { "Retry-After": "30" }]]);
  await assert.rejects(C.oauthToken(S, { code: "c", verifier: "v", redirectUri: R }, k), (e) => /Too many/.test(e.message));
  scriptFetch([[404, undefined]]);
  await assert.rejects(C.oauthToken(S, { code: "c", verifier: "v", redirectUri: R }, k), (e) => /does not offer sign-in for the extension/.test(e.message));
});

test("forget() after a plain 401: token and key gone, server kept", async () => {
  const k = await boundCfg();
  await C.forget();
  assert.deepStrictEqual(local, { server: S });
  assert.strictEqual(await KS.get(k.thumbprint), null);
});

test("sign out of a bound token: DELETE with proof, then the token and the key are gone", async () => {
  const k = await boundCfg();
  const seen = scriptFetch([[200, { ok: true }]]);
  assert.deepStrictEqual(await C.signOut(), { revoked: true });
  assert.strictEqual(seen[0].init.method, "DELETE");
  assert.ok(await verifyProof(k.publicRaw, "DELETE", "/api/v1/tokens/current", "", hdr(seen[0].init.headers)));
  assert.deepStrictEqual(local, { server: S }, "the token, its id and binding are forgotten; the server is remembered");
  assert.strictEqual(await KS.get(k.thumbprint), null);
});

test("sign out while offline still forgets the token and the key, and keeps the server", async () => {
  const k = await boundCfg();
  scriptFetch(["network"]);
  assert.deepStrictEqual(await C.signOut(), { revoked: false });
  assert.deepStrictEqual(local, { server: S });
  assert.strictEqual(await KS.get(k.thumbprint), null);
});

test("uploadPicture: the raw bytes with their type, the proof over sha256 of exactly those bytes (roadmap E1)", async () => {
  const k = await boundCfg();
  const seen = scriptFetch([[201, { id: "a1", content_type: "image/jpeg", size: 6, expires_ts: 1 }], [201, { id: "a2" }]]);
  const bytes = new Uint8Array([0xff, 0xd8, 0xff, 0x00, 0x80, 0xfe]);
  const r = await C.uploadPicture(new Blob([bytes], { type: "image/jpeg" }), "image/jpeg", "Strand photo é.jpg");
  assert.strictEqual(r.id, "a1");
  await C.uploadPicture(bytes, "image/png");
  const [a, b] = seen, h = a.init.headers;
  assert.strictEqual(a.url, S + "/api/v1/attachments");
  assert.strictEqual(a.init.method, "POST");
  assert.strictEqual(h["Content-Type"], "image/jpeg");
  assert.strictEqual(h["X-Filename"], "Strand%20photo%20%C3%A9.jpg");
  assert.strictEqual(h.Authorization, "Bearer smsgw_b");
  assert.deepStrictEqual(Array.from(a.init.body), Array.from(bytes), "the body is the bytes, not JSON or base64");
  assert.strictEqual(a.init.credentials, "omit");
  assert.ok(await verifyProof(k.publicRaw, "POST", "/api/v1/attachments", Buffer.from(bytes), hdr(h)), "proof over the raw bytes");
  assert.ok(!(await verifyProof(k.publicRaw, "POST", "/api/v1/attachments", "", hdr(h))));
  assert.strictEqual(b.init.headers["Content-Type"], "image/png");
  assert.ok(!("X-Filename" in b.init.headers));
});

test("an MMS send: attachments in the JSON body, the proof over it; refusals keep code and detail", async () => {
  const k = await boundCfg();
  const seen = scriptFetch([[202, { jobs: [{ id: "j1" }] }], [422, { error: "mms_too_large", detail: "307200" }], [413, { error: "payload_too_large", detail: "max 2097152 bytes" }]]);
  await C.send("+61412345678", "", { attachments: ["a1", "a2"] });
  const s = seen[0];
  assert.deepStrictEqual(JSON.parse(s.init.body), { to: "+61412345678", text: "", attachments: ["a1", "a2"] });
  assert.ok(await verifyProof(k.publicRaw, "POST", "/api/v1/messages", s.init.body, hdr(s.init.headers)));
  await assert.rejects(C.send("+61412345678", "", { attachments: ["a1"] }), (e) => e.kind === "api" && e.code === "mms_too_large" && e.detail === "307200");
  await assert.rejects(C.uploadPicture(new Uint8Array([1]), "image/jpeg"), (e) => e.status === 413 && e.code === "payload_too_large");
  assert.strictEqual(local.token, "smsgw_b", "a refusal keeps the token");
});
