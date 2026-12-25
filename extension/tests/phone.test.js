"use strict";
// Sign in with your phone, client side (spec 2026-12-26 sections 9.2, 9.3): request bodies and headers of the three public
// /oauth/phone routes against fakes, the poll loop, the poll secret kept in storage.session only, the code redeemed at
// /oauth/token with redirect_uri urn:smsgw:phone, the PKCE verifier, the public key and the key proof, the stored config, the
// server remembered after sign out, https only.
const test = require("node:test");
const assert = require("node:assert");
const nodeCrypto = require("node:crypto");
const { fakeIndexedDB, fakeStorage, scriptFetch, verifyProof } = require("./fakes.js");

const local = {}, session = {};
globalThis.self = { chrome: { storage: fakeStorage(local, session) } };
const C = require("../src/client.js");
const O = require("../src/oauth.js");
const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
C.useKeystore(KS);
const S = "https://sms.example.com";
const reset = (v) => { for (const k of Object.keys(local)) { delete local[k]; } Object.assign(local, v || {}); };
const hdr = (h) => ({ "X-Key-Timestamp": h["X-Key-Timestamp"], "X-Key-Signature": h["X-Key-Signature"] });
const b64u = (buf) => Buffer.from(buf).toString("base64url");
const START_OK = { request_id: "R2xvd2luZ1JlcXVlc3QwMQ", number_to_match: 47, expires_in: 120, poll_secret: "UG9sbFNlY3JldEJhc2U2NHVybDQzY2hhcmFjdGVyc0E", poll_interval_ms: 2000 };
const SECRET = START_OK.poll_secret;

test("start: POST /oauth/phone/start, exact JSON body, no token, no cookies, no secret", async () => {
  const seen = scriptFetch([[200, START_OK]]);
  const d = await C.phoneStart(S, { identifier: "me@example.com", challenge: "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", thumbprint: "tp".repeat(21) + "t", label: "Chrome <b>on</b> Linux!" });
  assert.deepStrictEqual(d, { id: START_OK.request_id, secret: SECRET, number: 47, expiresIn: 120, intervalMs: 2000 });
  const r = seen[0];
  assert.strictEqual(r.url, S + "/oauth/phone/start");
  assert.strictEqual(r.init.method, "POST");
  assert.strictEqual(r.init.credentials, "omit");
  assert.strictEqual(r.init.cache, "no-store");
  assert.deepStrictEqual(r.init.headers, { "Content-Type": "application/json" });
  assert.deepStrictEqual(JSON.parse(r.init.body), { client_id: "smsgw-extension", identifier: "me@example.com", code_challenge: "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    code_challenge_method: "S256", key_thumbprint: "tp".repeat(21) + "t", label: "Chrome b on b Linux" });
});

test("status and complete: path, method, the secret only in X-Login-Secret", async () => {
  const seen = scriptFetch([[200, { status: "pending", expires_in: 100, resend_in: 10 }], [200, { code: "THECODE", expires_in: 60 }]]);
  assert.strictEqual((await C.phoneStatus(S, "a/b", SECRET)).status, "pending");
  assert.deepStrictEqual(await C.phoneComplete(S, "r1", SECRET, {}), { code: "THECODE" });
  assert.deepStrictEqual(seen.map((s) => s.init.method + " " + s.url), ["GET " + S + "/oauth/phone/a%2Fb/status", "POST " + S + "/oauth/phone/r1/complete"]);
  for (const s of seen) {
    assert.strictEqual(s.init.headers["X-Login-Secret"], SECRET);
    assert.ok(!s.url.includes(SECRET) && !String(s.init.body || "").includes(SECRET));
    assert.ok(!("Authorization" in s.init.headers));
    assert.strictEqual(s.init.credentials, "omit");
  }
  assert.strictEqual(seen[0].init.body, undefined);
  assert.ok(!("Content-Type" in seen[0].init.headers));
  assert.strictEqual(seen[1].init.headers["Content-Type"], "application/json", "the server requires JSON on complete");
  assert.strictEqual(seen[1].init.body, "{}");
});

test("complete: the TOTP step (with the challenge for email recovery), then the code; a wrong code is a 401", async () => {
  const seen = scriptFetch([[200, { totp_required: true, email_recovery: true, challenge: "CH" }], [200, { code: "C2", expires_in: 60 }], [401, { error: "invalid credentials" }], [200, { code: "C3" }]]);
  assert.deepStrictEqual(await C.phoneComplete(S, "r1", "s", {}), { totp: true, emailRecovery: true, challenge: "CH" });
  assert.deepStrictEqual(await C.phoneComplete(S, "r1", "s", { code: "123456" }), { code: "C2" });
  await assert.rejects(C.phoneComplete(S, "r1", "s", { code: "000000" }), (e) => e.status === 401 && e.message === "That code was not accepted.");
  await C.phoneComplete(S, "r1", "s", { recovery_code: "abcd-efgh" });
  assert.deepStrictEqual(seen.map((s) => JSON.parse(s.init.body)), [{}, { code: "123456" }, { code: "000000" }, { recovery_code: "abcd-efgh" }]);
  assert.ok(!JSON.stringify(local).includes("C2"), "complete stores nothing");
});

test("complete: a token in the answer is not the contract (and is never stored); an empty answer is refused", async () => {
  reset({ server: S });
  scriptFetch([[200, { token: "smsgw_leak", token_id: "t" }]]);
  await assert.rejects(C.phoneComplete(S, "r", "s", {}), (e) => e.code === "invalid_response");
  assert.deepStrictEqual(local, { server: S });
  scriptFetch([[200, { request_id: "r" }]]);
  await assert.rejects(C.phoneStart(S, { identifier: "x", challenge: "c", thumbprint: "t" }), (e) => e.code === "invalid_response");
});

test("email recovery: the web login's route with the half-login challenge, no secret", async () => {
  const seen = scriptFetch([[202, { ok: true, message: "sent" }]]);
  await C.phoneEmailRecovery(S, "CH");
  assert.strictEqual(seen[0].url, S + "/api/v1/auth/login/totp/email-recovery");
  assert.deepStrictEqual(JSON.parse(seen[0].init.body), { challenge: "CH" });
  assert.ok(!("X-Login-Secret" in seen[0].init.headers));
});

test("public errors: disabled, invalid identifier, 429 with Retry-After, expired, network", async () => {
  const p = { identifier: "x", challenge: "c", thumbprint: "t" };
  scriptFetch([[404, { error: "phone_signin_disabled" }]]);
  await assert.rejects(C.phoneStart(S, p), (e) => /does not offer sign-in with your phone/.test(e.message));
  scriptFetch([[422, { error: "invalid_identifier" }]]);
  await assert.rejects(C.phoneStart(S, p), (e) => e.code === "invalid_identifier" && /email address or a mobile/.test(e.message));
  scriptFetch([[429, { error: "rate_limited" }, { "Retry-After": "7" }]]);
  await assert.rejects(C.phoneStart(S, p), (e) => e.retryAfter === 7 && /Too many/.test(e.message));
  scriptFetch([[410, { error: "expired" }]]);
  await assert.rejects(C.phoneComplete(S, "r", "s", {}), (e) => e.status === 410);
  scriptFetch(["network"]);
  await assert.rejects(C.phoneStart(S, p), (e) => e.kind === "network");
});

test("poll loop: every interval until approved; backoff on blips and 429; 404 ends at once; shouldStop", async () => {
  let seen = scriptFetch([[200, { status: "pending" }], [200, { status: "pending" }], [200, { status: "approved" }]]);
  const sleeps = [], got = [];
  const d = await C.phonePoll(S, "r1", SECRET, { intervalMs: 2000, sleep: async (ms) => { sleeps.push(ms); }, onStatus: (x) => got.push(x.status) });
  assert.strictEqual(d.status, "approved");
  assert.deepStrictEqual(sleeps, [2000, 2000]); assert.deepStrictEqual(got, ["pending", "pending", "approved"]);
  assert.ok(seen.every((s) => s.url === S + "/oauth/phone/r1/status" && s.init.headers["X-Login-Secret"] === SECRET));
  scriptFetch(["network", [429, { error: "rate_limited" }, { "Retry-After": "5" }], [200, { status: "awaiting_code" }]]);
  sleeps.length = 0;
  assert.strictEqual((await C.phonePoll(S, "r", "s", { intervalMs: 2000, sleep: async (ms) => { sleeps.push(ms); } })).status, "awaiting_code");
  assert.deepStrictEqual(sleeps, [4000, 5000]);
  scriptFetch(["network"]);
  await assert.rejects(C.phonePoll(S, "r", "s", { maxFailures: 3, sleep: async () => {} }), (e) => e.kind === "network");
  seen = scriptFetch([[404, { error: "not_found" }]]);
  await assert.rejects(C.phonePoll(S, "r", "s", { sleep: async () => {} }), (e) => e.status === 404);
  assert.strictEqual(seen.length, 1);
  seen = scriptFetch([[200, { status: "pending" }]]);
  let n = 0;
  assert.strictEqual((await C.phonePoll(S, "r", "s", { sleep: async () => {}, shouldStop: () => ++n > 3 })).status, "stopped");
  for (const st of ["approved", "awaiting_code", "denied", "expired", "cancelled", "superseded", "completed"]) {
    scriptFetch([[200, { status: st }]]);
    assert.strictEqual((await C.phonePoll(S, "r", "s", { sleep: async () => {} })).status, st);
  }
});

test("storage.session helpers keep the poll secret and the verifier out of storage.local", async () => {
  reset({ server: S });
  await C.sessionSet("phoneSignin", { id: "r1", secret: SECRET, verifier: "VER" });
  assert.strictEqual((await C.sessionGet("phoneSignin")).secret, SECRET);
  assert.ok(!JSON.stringify(local).includes(SECRET) && !JSON.stringify(local).includes("VER"));
  await C.sessionRemove("phoneSignin");
  assert.strictEqual(await C.sessionGet("phoneSignin"), undefined);
});

// A fake server for the whole flow: it remembers the start's challenge and thumbprint and checks the token request the way
// spec section 3.3 says (PKCE, thumbprint of public_key, the sentinel redirect, the key proof).
function fakeServer(opts) {
  opts = opts || {};
  const log = [], st = { polls: 0 };
  globalThis.fetch = async (url, init) => {
    const u = new URL(url), body = init.body ? JSON.parse(init.body) : null;
    log.push({ path: u.pathname, init, body });
    const res = (status, b) => ({ ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => b });
    if (u.pathname === "/oauth/phone/start") { st.start = body; return res(200, START_OK); }
    if (u.pathname.endsWith("/status")) { st.polls++; return res(200, { status: st.polls < 2 ? "pending" : "approved", expires_in: 100, resend_in: 0 }); }
    if (u.pathname.endsWith("/complete")) {
      if (opts.totp && !body.code) { return res(200, { totp_required: true, email_recovery: false, challenge: "CH" }); }
      return res(200, { code: "PHONECODE", expires_in: 60 });
    }
    if (u.pathname === "/oauth/token") {
      const chal = b64u(nodeCrypto.createHash("sha256").update(body.code_verifier).digest());
      const tp = b64u(nodeCrypto.createHash("sha256").update(Buffer.from(body.public_key, "base64url")).digest());
      const good = body.grant_type === "authorization_code" && body.client_id === "smsgw-extension" && body.code === "PHONECODE" &&
        body.redirect_uri === "urn:smsgw:phone" && chal === st.start.code_challenge && tp === st.start.key_thumbprint &&
        await verifyProof(body.public_key, "POST", "/oauth/token", init.body, hdr(init.headers));
      if (!good) { return res(400, { error: "invalid_grant" }); }
      return res(200, { access_token: "smsgw_fresh", token_type: "key-bound", scope: "read send", token_id: "t3", label: "Browser extension (Chrome on Linux)", key_thumbprint: tp });
    }
    if (u.pathname === "/api/v1/tokens/current") { return res(200, { ok: true }); }
    return res(404, { error: "not_found" });
  };
  return { log, st };
}

// What signin.js does, without the DOM.
async function phoneSignIn(server, identifier, totpCode) {
  const key = await C.newSignInKey(), verifier = O.newVerifier();
  const d = await C.phoneStart(server, { identifier, challenge: await O.challengeFor(verifier), thumbprint: key.thumbprint, label: "Chrome on Linux" });
  await C.phonePoll(server, d.id, d.secret, { sleep: async () => {} });
  let r = await C.phoneComplete(server, d.id, d.secret, {});
  if (r.totp) { r = await C.phoneComplete(server, d.id, d.secret, { code: totpCode }); }
  return { key, stored: await C.redeemPhoneCode(server, r.code, verifier, key.thumbprint) };
}

test("the whole flow: start -> poll -> complete -> /oauth/token with the sentinel, verifier, public key and key proof; stored like before", async () => {
  const oldKey = await KS.newKey();
  reset({ server: S, token: "smsgw_old", token_id: "t1", bound: true, thumbprint: oldKey.thumbprint });
  const { log } = fakeServer();
  const { key, stored } = await phoneSignIn(S, "+61412345678");
  assert.deepStrictEqual(log.map((l) => l.init.method + " " + l.path), ["POST /oauth/phone/start", "GET /oauth/phone/R2xvd2luZ1JlcXVlc3QwMQ/status",
    "GET /oauth/phone/R2xvd2luZ1JlcXVlc3QwMQ/status", "POST /oauth/phone/R2xvd2luZ1JlcXVlc3QwMQ/complete", "POST /oauth/token", "DELETE /api/v1/tokens/current"]);
  const tok = log[4];
  assert.deepStrictEqual(Object.keys(tok.body).sort(), ["client_id", "code", "code_verifier", "grant_type", "public_key", "redirect_uri"]);
  assert.strictEqual(tok.body.redirect_uri, "urn:smsgw:phone");
  assert.strictEqual(tok.body.public_key, key.publicRaw);
  assert.ok(await verifyProof(key.publicRaw, "POST", "/oauth/token", tok.init.body, hdr(tok.init.headers)), "the key proof on /oauth/token");
  assert.ok(!("X-Login-Secret" in tok.init.headers) && !("Authorization" in tok.init.headers));
  assert.deepStrictEqual(local, { server: S, token: "smsgw_fresh", token_id: "t3", bound: true, thumbprint: key.thumbprint });
  assert.strictEqual(stored.thumbprint, key.thumbprint);
  const del = log[5];
  assert.strictEqual(del.init.headers.Authorization, "Bearer smsgw_old");
  assert.ok(await verifyProof(oldKey.publicRaw, "DELETE", "/api/v1/tokens/current", "", hdr(del.init.headers)), "the old token is revoked with the OLD key");
  assert.strictEqual(await KS.get(oldKey.thumbprint), null);
  assert.ok(!JSON.stringify(local).includes("PHONECODE") && !JSON.stringify(local).includes(SECRET));
});

test("the whole flow with the TOTP step", async () => {
  reset({ server: S });
  const { log } = fakeServer({ totp: true });
  await phoneSignIn(S, "me@example.com", "123456");
  const completes = log.filter((l) => l.path.endsWith("/complete")).map((l) => l.body);
  assert.deepStrictEqual(completes, [{}, { code: "123456" }]);
  assert.strictEqual(local.token, "smsgw_fresh");
});

test("redeem: a wrong verifier, another key or a refused code store nothing; a missing key fails before any request", async () => {
  reset({ server: S, token: "smsgw_keep" });
  fakeServer();
  const key = await KS.newKey(), verifier = O.newVerifier();
  await C.phoneStart(S, { identifier: "x", challenge: await O.challengeFor(verifier), thumbprint: key.thumbprint });
  await assert.rejects(C.redeemPhoneCode(S, "PHONECODE", O.newVerifier(), key.thumbprint), (e) => e.code === "invalid_grant" && /not accepted/.test(e.message));
  const other = await KS.newKey();
  await assert.rejects(C.redeemPhoneCode(S, "PHONECODE", verifier, other.thumbprint), (e) => e.code === "invalid_grant");
  await assert.rejects(C.redeemPhoneCode(S, "WRONG", verifier, key.thumbprint), (e) => e.code === "invalid_grant");
  assert.deepStrictEqual(local, { server: S, token: "smsgw_keep" });
  let called = false; globalThis.fetch = async () => { called = true; };
  await assert.rejects(C.redeemPhoneCode(S, "PHONECODE", verifier, "gone"), (e) => e.code === "key_missing");
  assert.ok(!called);
});

test("after sign out the server is remembered (the next sign-in tab is prefilled) and the key is deleted", async () => {
  reset({ server: S });
  fakeServer();
  const { key } = await phoneSignIn(S, "me@example.com");
  assert.strictEqual(local.token, "smsgw_fresh");
  assert.deepStrictEqual(await C.signOut(), { revoked: true });
  assert.deepStrictEqual(local, { server: S });
  assert.deepStrictEqual(await C.load(), { server: S });
  assert.strictEqual(await KS.get(key.thumbprint), null);
});

test("https only: plain http is refused for every server, localhost and private networks included", () => {
  for (const bad of ["http://sms.example.com", "http://localhost:8080", "http://192.168.1.5", "http://10.0.0.1"]) {
    assert.strictEqual(C.serverProblem(C.normaliseServer(bad)), "Use https://. Plain http:// is not allowed.", bad);
  }
  assert.strictEqual(C.serverProblem(C.normaliseServer("sms.example.com")), "");
  assert.strictEqual(C.normaliseServer("ftp://x"), "");
});
