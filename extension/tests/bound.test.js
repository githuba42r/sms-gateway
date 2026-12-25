"use strict";
// client.js with a browser-bound token: proofs on every request, the key_proof_* 401s, the 403 allow-list answers, the OAuth flow
// (fake identity, real WebCrypto, fake IndexedDB), phone sign-in binding and sign out.
const test = require("node:test");
const assert = require("node:assert");
const { fakeIndexedDB, fakeStorage, scriptFetch, verifyProof } = require("./fakes.js");

const local = {}, session = {};
const R = "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/";
let flow = async () => { throw new Error("no flow"); }, launched = [];
globalThis.self = { chrome: { storage: fakeStorage(local, session),
  identity: { getRedirectURL: () => R, launchWebAuthFlow: async (d) => { launched.push(d); return flow(d); } } } };
const C = require("../src/client.js");
const IDB = fakeIndexedDB();
const KS = require("../src/keystore.js").make({ indexedDB: IDB });
const keyCount = () => IDB.dbs.get("smsgw-extension").stores.get("keys").size;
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

test("an unbound config sends no proof headers", async () => {
  reset({ server: S, token: "smsgw_u" });
  const seen = scriptFetch([[200, { conversations: [] }]]);
  await C.conversations();
  assert.deepStrictEqual(Object.keys(seen[0].init.headers), ["Authorization"]);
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
  await assert.rejects(C.oauthToken(S, { code: "c", verifier: "v", redirectUri: R }, k), (e) => /does not offer account sign-in/.test(e.message));
});

// The fake authorize server: checks the request, answers with ?code&state like the real redirect.
function authorizeOk(check) {
  return async (d) => {
    const u = new URL(d.url), q = u.searchParams;
    assert.strictEqual(d.interactive, true);
    if (check) { check(q); }
    return q.get("redirect_uri") + "?code=THECODE&state=" + encodeURIComponent(q.get("state"));
  };
}

test("oauthSignIn: happy path stores {server, token, token_id, bound, thumbprint}; the previous token is revoked with its own proof", async () => {
  const old = await boundCfg();
  let q0;
  flow = authorizeOk((q) => { q0 = q; });
  let authorized = 0;
  const seen = scriptFetch([[200, null], [200, { ok: true }]]);
  globalThis.fetch = (inner => async (url, init) => {
    if (url === S + "/oauth/token") {
      const b = JSON.parse(init.body);
      // the server's PKCE and thumbprint checks
      const chal = Buffer.from(require("node:crypto").createHash("sha256").update(b.code_verifier).digest()).toString("base64url");
      assert.strictEqual(chal, q0.get("code_challenge"));
      const tp = Buffer.from(require("node:crypto").createHash("sha256").update(Buffer.from(b.public_key, "base64url")).digest()).toString("base64url");
      assert.strictEqual(tp, q0.get("key_thumbprint"));
      assert.strictEqual(b.redirect_uri, q0.get("redirect_uri")); assert.strictEqual(b.code, "THECODE");
      assert.ok(await verifyProof(b.public_key, "POST", "/oauth/token", init.body, hdr(init.headers)));
      seen.push({ url, init });
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ access_token: "smsgw_fresh", token_type: "key-bound", scope: "read send", token_id: "t3", label: "Browser extension (Chrome on Linux)", key_thumbprint: tp }) };
    }
    return inner(url, init);
  })(globalThis.fetch);
  const r = await C.oauthSignIn(S, { label: "Chrome on Linux", onAuthorized: () => authorized++ });
  assert.strictEqual(authorized, 1);
  assert.strictEqual(q0.get("redirect_uri"), R);
  assert.strictEqual(q0.get("code_challenge_method"), "S256");
  assert.strictEqual(q0.get("label"), "Chrome on Linux");
  assert.deepStrictEqual(local, { server: S, token: "smsgw_fresh", token_id: "t3", bound: true, thumbprint: r.thumbprint });
  assert.notStrictEqual(r.thumbprint, old.thumbprint, "a new key for every registration");
  const del = seen.find((s) => s.init && s.init.method === "DELETE");
  assert.ok(del, "previous token revoked");
  assert.strictEqual(del.init.headers.Authorization, "Bearer smsgw_b");
  assert.ok(await verifyProof(old.publicRaw, "DELETE", "/api/v1/tokens/current", "", hdr(del.init.headers)), "signed with the OLD key");
  assert.strictEqual(await KS.get(old.thumbprint), null, "the old key is deleted");
  assert.ok(await KS.get(r.thumbprint));
  assert.ok(!JSON.stringify(local).includes("THECODE"));
});

test("oauthSignIn failures: window closed, access denied, state mismatch, token refused; nothing stored, the new key deleted", async () => {
  const cases = [
    [async () => { throw new Error("The user did not approve access."); }, "closed", /window was closed/],
    [async () => { throw new Error("User cancelled or denied access."); }, "closed", /window was closed/],
    [async () => { throw new Error("Authorization page could not be loaded."); }, "unreachable", /Could not open/],
    [async () => undefined, "closed", /window was closed/],
    [async (d) => new URL(d.url).searchParams.get("redirect_uri") + "?error=access_denied&state=" + new URL(d.url).searchParams.get("state"), "access_denied", /not allowed/],
    [async (d) => new URL(d.url).searchParams.get("redirect_uri") + "?code=X&state=forged", "state_mismatch", /did not belong/],
    [async (d) => new URL(d.url).searchParams.get("redirect_uri") + "?error=server_error&state=" + new URL(d.url).searchParams.get("state"), "server_error", /had a problem/]
  ];
  await KS.newKey();
  const before = keyCount();
  for (const [f, code, msg] of cases) {
    reset({ server: S, token: "smsgw_keep" });
    flow = f;
    const seen = scriptFetch([[500, {}]]);
    await assert.rejects(C.oauthSignIn(S, {}), (e) => e.kind === "oauth" && e.code === code && msg.test(e.message), code);
    assert.strictEqual(seen.length, 0, "no token request");
    assert.deepStrictEqual(local, { server: S, token: "smsgw_keep" });
  }
  flow = authorizeOk();
  scriptFetch([[400, { error: "invalid_grant" }]]);
  await assert.rejects(C.oauthSignIn(S, {}), (e) => e.code === "invalid_grant");
  assert.deepStrictEqual(local, { server: S, token: "smsgw_keep" });
  assert.strictEqual(keyCount(), before, "every key made by the failed attempts is deleted");
});

test("oauthSignIn: no identity API, or no key storage, fails clearly before any window", async () => {
  const ident = self.chrome.identity;
  delete self.chrome.identity;
  await assert.rejects(C.oauthSignIn(S, {}), (e) => e.code === "no_identity");
  self.chrome.identity = ident;
  C.useKeystore(require("../src/keystore.js").make({}));
  launched = [];
  await assert.rejects(C.oauthSignIn(S, {}), (e) => e.code === "no_keystore" && /private key/.test(e.message));
  assert.strictEqual(launched.length, 0);
  C.useKeystore(KS);
});

test("phone sign-in: start sends public_key; complete carries the proof; a key-bound answer is stored bound", async () => {
  reset({ server: S, token: "smsgw_old" });
  const k = await KS.newKey();
  let seen = scriptFetch([[200, { request_id: "r1", number_to_match: 47, expires_in: 120, poll_secret: "sec" }]]);
  await C.phoneStart(S, "me@example.com", "Chrome on Linux", k.publicRaw);
  assert.deepStrictEqual(JSON.parse(seen[0].init.body), { identifier: "me@example.com", client: "extension", label: "Chrome on Linux", public_key: k.publicRaw });
  seen = scriptFetch([[200, { token: "smsgw_ph", token_id: "t7", token_type: "key-bound" }]]);
  await C.phoneComplete(S, "r1", "sec", { replaces_token: "smsgw_old" }, k.thumbprint);
  const s = seen[0];
  assert.strictEqual(s.url, S + "/api/v1/auth/phone/r1/complete");
  assert.strictEqual(s.init.headers["X-Login-Secret"], "sec");
  assert.ok(await verifyProof(k.publicRaw, "POST", "/api/v1/auth/phone/r1/complete", s.init.body, hdr(s.init.headers)));
  assert.deepStrictEqual(local, { server: S, token: "smsgw_ph", token_id: "t7", bound: true, thumbprint: k.thumbprint });
});

test("phone sign-in against an older server (unbound answer): stored unbound, the unused key deleted", async () => {
  reset({ server: S });
  const k = await KS.newKey();
  scriptFetch([[200, { token: "smsgw_legacy", token_id: "t8" }]]);
  await C.phoneComplete(S, "r1", "sec", {}, k.thumbprint);
  assert.deepStrictEqual(local, { server: S, token: "smsgw_legacy", token_id: "t8" });
  assert.strictEqual(await KS.get(k.thumbprint), null);
});

test("sign out of a bound token: DELETE with proof, then the token and the key are gone", async () => {
  const k = await boundCfg();
  const seen = scriptFetch([[200, { ok: true }]]);
  assert.deepStrictEqual(await C.signOut(), { revoked: true });
  assert.strictEqual(seen[0].init.method, "DELETE");
  assert.ok(await verifyProof(k.publicRaw, "DELETE", "/api/v1/tokens/current", "", hdr(seen[0].init.headers)));
  assert.deepStrictEqual(local, { server: S });
  assert.strictEqual(await KS.get(k.thumbprint), null);
});

test("manual token after a bound one: save() drops the binding", async () => {
  await boundCfg();
  await C.save(S, "smsgw_manual");
  assert.deepStrictEqual(local, { server: S, token: "smsgw_manual" });
});
