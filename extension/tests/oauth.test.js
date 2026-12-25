"use strict";
const test = require("node:test");
const assert = require("node:assert");
const O = require("../src/oauth.js");
const { verifyProof, sha256hex, enc } = require("./fakes.js");

test("PKCE: the RFC 7636 Appendix B pair", async () => {
  assert.strictEqual(await O.challengeFor("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM");
});

test("verifier: fresh, base64url, inside 43-128 chars", () => {
  const v = O.newVerifier(), w = O.newVerifier();
  assert.match(v, /^[A-Za-z0-9_-]{86}$/);
  assert.ok(v.length >= 43 && v.length <= 128);
  assert.notStrictEqual(v, w);
});

test("b64url round trip, no padding", () => {
  const b = new Uint8Array([0, 251, 255, 62, 63, 1]);
  assert.strictEqual(O.b64url(b), "APv_Pj8B");
  assert.deepStrictEqual(Array.from(O.b64urlDecode("APv_Pj8B")), Array.from(b));
});

test("no browser-window flow is left: the authorize-page helpers are gone (user ruling, spec section 9)", () => {
  for (const f of ["authorizeUrl", "parseRedirect", "flowError", "newState"]) { assert.strictEqual(O[f], undefined, f); }
});

test("signingString and sha256hex (empty body is the hash of nothing)", async () => {
  assert.strictEqual(await O.sha256hex(new Uint8Array(0)), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
  assert.strictEqual(await O.signingString("get", "/api/v1/devices", new Uint8Array(0), 1700000000),
    "GET|/api/v1/devices|e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855|1700000000");
  assert.strictEqual(await O.signingString("POST", "/oauth/token", enc("{}"), 5), "POST|/oauth/token|" + sha256hex("{}") + "|5");
});

test("proofHeaders: timestamp in seconds, a P-256 signature that verifies over the contract string", async () => {
  const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, false, ["sign", "verify"]);
  const pub = O.b64url(new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey)));
  const sign = async (bytes) => O.b64url(new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, pair.privateKey, bytes)));
  const body = '{"to":"+61412345678","text":"hi"}';
  const h = await O.proofHeaders("POST", "/api/v1/messages?x=1", enc(body), sign, 1700000000999);
  assert.deepStrictEqual(Object.keys(h).sort(), ["X-Key-Signature", "X-Key-Timestamp"]);
  assert.strictEqual(h["X-Key-Timestamp"], "1700000000");
  assert.match(h["X-Key-Signature"], /^[A-Za-z0-9_-]{86}$/, "64 raw bytes, base64url, no padding");
  assert.ok(await verifyProof(pub, "POST", "/api/v1/messages?x=1", body, h));
  assert.ok(!(await verifyProof(pub, "POST", "/api/v1/messages", body, h)), "the query is covered");
  assert.ok(!(await verifyProof(pub, "POST", "/api/v1/messages?x=1", body + " ", h)), "the body is covered");
  assert.ok(!(await verifyProof(pub, "POST", "/api/v1/messages?x=1", body, Object.assign({}, h, { "X-Key-Timestamp": "1700000001" }))), "the time is covered");
});

test("wirePath: the path and query as fetch sends them, no bare '?'", () => {
  assert.strictEqual(O.wirePath("https://s.example", "/api/v1/messages?conversation=%2B61&order=desc"), "/api/v1/messages?conversation=%2B61&order=desc");
  assert.strictEqual(O.wirePath("https://s.example", "/api/v1/devices?"), "/api/v1/devices");
  assert.strictEqual(O.wirePath("https://s.example:8443", "/oauth/token"), "/oauth/token");
});
