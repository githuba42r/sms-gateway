"use strict";
const test = require("node:test");
const assert = require("node:assert");
const O = require("../src/oauth.js");
const { verifyProof, sha256hex, enc } = require("./fakes.js");

test("PKCE: the RFC 7636 Appendix B pair", async () => {
  assert.strictEqual(await O.challengeFor("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"), "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM");
});

test("verifier and state: fresh, base64url, verifier inside 43-128 chars", () => {
  const v = O.newVerifier(), w = O.newVerifier(), s = O.newState();
  assert.match(v, /^[A-Za-z0-9_-]{86}$/);
  assert.ok(v.length >= 43 && v.length <= 128);
  assert.notStrictEqual(v, w);
  assert.match(s, /^[A-Za-z0-9_-]{43}$/);
  assert.notStrictEqual(s, O.newState());
});

test("b64url round trip, no padding", () => {
  const b = new Uint8Array([0, 251, 255, 62, 63, 1]);
  assert.strictEqual(O.b64url(b), "APv_Pj8B");
  assert.deepStrictEqual(Array.from(O.b64urlDecode("APv_Pj8B")), Array.from(b));
});

test("authorizeUrl carries every contract parameter", () => {
  const u = new URL(O.authorizeUrl("https://sms.example.com/", { redirectUri: "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/", state: "st", challenge: "ch", thumbprint: "tp", label: "Chrome on Linux" }));
  assert.strictEqual(u.origin + u.pathname, "https://sms.example.com/oauth/authorize");
  const q = Object.fromEntries(u.searchParams);
  assert.deepStrictEqual(q, { response_type: "code", client_id: "smsgw-extension", redirect_uri: "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/",
    state: "st", code_challenge: "ch", code_challenge_method: "S256", key_thumbprint: "tp", scope: "read send", label: "Chrome on Linux" });
});

test("parseRedirect: code, state mismatch, errors, junk", () => {
  const R = "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/";
  assert.deepStrictEqual(O.parseRedirect(R + "?code=abc&state=s1", "s1"), { code: "abc" });
  assert.deepStrictEqual(O.parseRedirect(R + "?code=abc&state=s2", "s1"), { error: "state_mismatch" });
  assert.deepStrictEqual(O.parseRedirect(R + "?code=abc", "s1"), { error: "state_mismatch" });
  assert.deepStrictEqual(O.parseRedirect(R + "?code=abc&state=", ""), { error: "state_mismatch" }, "no expected state is never a match");
  // an error that does not carry our state is not believed either
  assert.deepStrictEqual(O.parseRedirect(R + "?error=access_denied&state=other", "s1"), { error: "state_mismatch" });
  assert.deepStrictEqual(O.parseRedirect(R + "?error=access_denied&state=s1", "s1"), { error: "access_denied" });
  assert.deepStrictEqual(O.parseRedirect(R + "?error=server_error&state=s1", "s1"), { error: "server_error" });
  assert.deepStrictEqual(O.parseRedirect(R + "?error=%3Cscript%3E&state=s1", "s1"), { error: "invalid_response" });
  assert.deepStrictEqual(O.parseRedirect(R + "?state=s1", "s1"), { error: "invalid_response" });
  assert.deepStrictEqual(O.parseRedirect("not a url", "s1"), { error: "invalid_response" });
  assert.deepStrictEqual(O.parseRedirect(undefined, "s1"), { error: "invalid_response" });
  assert.deepStrictEqual(O.parseRedirect(R + "#code=abc&state=s1", "s1"), { code: "abc" });
});

test("flowError: closing the window (Chrome and Firefox wording), unreachable page, other", () => {
  assert.strictEqual(O.flowError(new Error("The user did not approve access.")), "closed");
  assert.strictEqual(O.flowError(new Error("User cancelled or denied access.")), "closed");
  assert.strictEqual(O.flowError(new Error("Authorization page could not be loaded.")), "unreachable");
  assert.strictEqual(O.flowError(new Error("boom")), "flow_failed");
  assert.strictEqual(O.flowError(undefined), "flow_failed");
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
