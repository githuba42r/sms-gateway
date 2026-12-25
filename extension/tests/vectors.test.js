"use strict";
// The shared contract with the server (docs/test-vectors-extension-oauth.json): PKCE pairs, signing strings and signatures (the redirect shapes are for the server; the extension has no browser-window flow).
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const O = require("../src/oauth.js");

const V = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "docs", "test-vectors-extension-oauth.json"), "utf8"));

test("every PKCE pair in the shared vectors", async () => {
  for (const p of V.pkce.pairs) { assert.strictEqual(await O.challengeFor(p.code_verifier), p.code_challenge); }
});

test("the signing string and the server's signature for every request case verify with the shared public key", async () => {
  const jwk = V.key.jwk;
  const pub = await crypto.subtle.importKey("jwk", { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y }, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
  for (const c of V.proofs.cases) {
    const body = new TextEncoder().encode(c.body || "");
    const s = await O.signingString(c.method, c.path_with_query, body, c.timestamp);
    assert.strictEqual(s, c.signing_string, "signing string for " + c.method + " " + c.path_with_query);
    const sig = O.b64urlDecode(c.signature_b64url);
    assert.ok(await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, pub, sig, new TextEncoder().encode(s)), "signature for " + c.path_with_query);
  }
});
