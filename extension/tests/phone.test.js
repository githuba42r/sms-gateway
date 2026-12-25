"use strict";
const test = require("node:test");
const assert = require("node:assert");

const local = { server: "https://sms.example.com", token: "smsgw_old", token_id: "t0" };
const session = {};
globalThis.self = {
  chrome: { storage: {
    local: { get: (k, cb) => cb(Object.assign({}, local)), set: (v, cb) => { Object.assign(local, v); cb && cb(); },
      remove: (k, cb) => { [].concat(k).forEach((x) => delete local[x]); cb && cb(); } },
    session: { get: (k, cb) => cb(k in session ? { [k]: session[k] } : {}), set: (v, cb) => { Object.assign(session, v); cb && cb(); },
      remove: (k, cb) => { delete session[k]; cb && cb(); } } } }
};
const C = require("../src/client.js");

// A fake fetch driven by a queue of [status, body, headers?] answers; records every request.
function script(answers) {
  const seen = [];
  globalThis.fetch = async (url, init) => {
    seen.push({ url, init });
    const a = answers.length > 1 ? answers.shift() : answers[0];
    if (a === "network") { throw new TypeError("network"); }
    const [status, body, headers] = a;
    return { ok: status >= 200 && status < 300, status, headers: { get: (h) => (headers || {})[h] || null }, json: async () => body };
  };
  return seen;
}
const S = "https://sms.example.com";

test("start: request shape, client=extension, sanitised label, no cookies, no secret in the URL", async () => {
  const seen = script([[200, { request_id: "r1", number_to_match: 47, expires_in: 120, poll_secret: "sec", poll_interval_ms: 2000 }]]);
  const d = await C.phoneStart(S, "me@example.com", "Chrome <b>on</b> Linux!");
  assert.strictEqual(d.number_to_match, 47);
  assert.strictEqual(seen[0].url, S + "/api/v1/auth/phone/start");
  assert.strictEqual(seen[0].init.method, "POST");
  assert.strictEqual(seen[0].init.credentials, "omit");
  assert.deepStrictEqual(JSON.parse(seen[0].init.body), { identifier: "me@example.com", client: "extension", label: "Chrome b on b Linux" });
  assert.ok(!("Authorization" in seen[0].init.headers));
});

test("status/resend/cancel/complete: path, method, secret only in X-Login-Secret", async () => {
  const seen = script([[200, { status: "pending" }]]);
  await C.phoneStatus(S, "a/b", "SECRET");
  await C.phoneResend(S, "r1", "SECRET");
  await C.phoneCancel(S, "r1", "SECRET");
  assert.deepStrictEqual(seen.map((s) => s.init.method + " " + s.url), [
    "GET " + S + "/api/v1/auth/phone/a%2Fb/status", "POST " + S + "/api/v1/auth/phone/r1/resend", "POST " + S + "/api/v1/auth/phone/r1/cancel"]);
  for (const s of seen) {
    assert.strictEqual(s.init.headers["X-Login-Secret"], "SECRET");
    assert.ok(!s.url.includes("SECRET"));
    assert.ok(!String(s.init.body || "").includes("SECRET"));
  }
  assert.strictEqual(seen[1].init.headers["Content-Type"], "application/json");
});

test("complete: token is stored with its id; replaces_token and code travel in the body", async () => {
  const seen = script([[200, { token: "smsgw_new", token_id: "t1", scopes: ["read", "send"], label: "Browser extension (X)" }]]);
  const d = await C.phoneComplete(S, "r1", "SECRET", { replaces_token: "smsgw_old" });
  assert.strictEqual(d.token, "smsgw_new");
  assert.strictEqual(local.token, "smsgw_new"); assert.strictEqual(local.token_id, "t1"); assert.strictEqual(local.server, S);
  assert.deepStrictEqual(JSON.parse(seen[0].init.body), { replaces_token: "smsgw_old" });
  assert.strictEqual(seen[0].init.headers["Content-Type"], "application/json");
  assert.ok(!seen[0].url.includes("SECRET") && !seen[0].url.includes("smsgw_"));
});

test("complete: totp_required stores nothing; the code step posts the code", async () => {
  local.token = "smsgw_keep";
  const seen = script([[200, { totp_required: true, email_recovery: true }], [200, { token: "smsgw_t2", token_id: "t2" }]]);
  const a = await C.phoneComplete(S, "r1", "S", {});
  assert.deepStrictEqual(a, { totp_required: true, email_recovery: true });
  assert.strictEqual(local.token, "smsgw_keep");
  await C.phoneComplete(S, "r1", "S", { code: "123456" });
  assert.deepStrictEqual(JSON.parse(seen[1].init.body), { code: "123456" });
  assert.strictEqual(local.token, "smsgw_t2");
});

test("complete: a wrong code is a 401 with a generic message and stores nothing", async () => {
  local.token = "smsgw_keep";
  script([[401, { error: "invalid credentials" }]]);
  await assert.rejects(C.phoneComplete(S, "r1", "S", { code: "000000" }), (e) => e.status === 401 && /not accepted/.test(e.message));
  assert.strictEqual(local.token, "smsgw_keep");
});

test("public errors: 404 disabled, 422, 429 with Retry-After, network", async () => {
  script([[404, { error: "phone_signin_disabled" }]]);
  await assert.rejects(C.phoneStart(S, "x", "l"), (e) => /does not offer phone sign-in/.test(e.message));
  script([[422, { error: "invalid_identifier" }]]);
  await assert.rejects(C.phoneStart(S, "x", "l"), (e) => /email address or a mobile/.test(e.message));
  script([[429, { error: "rate_limited" }, { "Retry-After": "7" }]]);
  await assert.rejects(C.phoneStart(S, "x", "l"), (e) => e.retryAfter === 7 && /Too many/.test(e.message));
  script(["network"]);
  await assert.rejects(C.phoneStart(S, "x", "l"), (e) => e.kind === "network");
});

test("poll loop: polls every interval until approved, with a fake sleep", async () => {
  const seen = script([[200, { status: "pending" }], [200, { status: "pending" }], [200, { status: "approved" }]]);
  const sleeps = [], got = [];
  const d = await C.phonePoll(S, "r1", "S", { intervalMs: 2000, sleep: async (ms) => { sleeps.push(ms); }, onStatus: (x) => got.push(x.status) });
  assert.strictEqual(d.status, "approved");
  assert.deepStrictEqual(sleeps, [2000, 2000]);
  assert.deepStrictEqual(got, ["pending", "pending", "approved"]);
  assert.strictEqual(seen.length, 3);
  assert.ok(seen.every((s) => s.init.headers["X-Login-Secret"] === "S" && !s.url.includes("S?") && !s.url.includes("secret")));
});

test("poll loop: runs under node mock timers (2 s cadence)", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const seen = script([[200, { status: "pending" }], [200, { status: "denied" }]]);
  const p = C.phonePoll(S, "r1", "S", {});
  for (let i = 0; i < 20 && seen.length < 2; i++) { await Promise.resolve(); await new Promise((r) => setImmediate(r)); t.mock.timers.tick(2000); }
  assert.strictEqual((await p).status, "denied");
  assert.strictEqual(seen.length, 2);
});

test("poll loop: every terminal status ends the loop", async () => {
  for (const st of ["approved", "awaiting_code", "denied", "expired", "cancelled", "superseded", "completed", "suspended"]) {
    script([[200, { status: st }]]);
    assert.strictEqual((await C.phonePoll(S, "r", "s", { sleep: async () => {} })).status, st);
  }
});

test("poll loop: network blips and 429 back off then recover; repeated failure throws; 404 ends at once", async () => {
  script(["network", [429, { error: "rate_limited" }, { "Retry-After": "5" }], [200, { status: "approved" }]]);
  const sleeps = [];
  const d = await C.phonePoll(S, "r", "s", { intervalMs: 2000, sleep: async (ms) => { sleeps.push(ms); } });
  assert.strictEqual(d.status, "approved");
  assert.deepStrictEqual(sleeps, [4000, 5000]);
  script(["network"]);
  await assert.rejects(C.phonePoll(S, "r", "s", { maxFailures: 3, sleep: async () => {} }), (e) => e.kind === "network");
  const seen = script([[404, { error: "not_found" }]]);
  await assert.rejects(C.phonePoll(S, "r", "s", { sleep: async () => {} }), (e) => e.status === 404);
  assert.strictEqual(seen.length, 1);
});

test("poll loop: shouldStop ends it without another request", async () => {
  const seen = script([[200, { status: "pending" }]]);
  let n = 0;
  const d = await C.phonePoll(S, "r", "s", { sleep: async () => {}, shouldStop: () => ++n > 2 });
  assert.strictEqual(d.status, "stopped");
  assert.strictEqual(seen.length, 2);
});

test("session storage helpers keep the secret out of local storage", async () => {
  await C.sessionSet("phoneSignin", { id: "r1", secret: "SECRET" });
  assert.strictEqual((await C.sessionGet("phoneSignin")).secret, "SECRET");
  assert.ok(!JSON.stringify(local).includes("SECRET"));
  await C.sessionRemove("phoneSignin");
  assert.strictEqual(await C.sessionGet("phoneSignin"), undefined);
});

test("signOut revokes the bearer then clears the token, keeping the server", async () => {
  Object.assign(local, { server: S, token: "smsgw_x", token_id: "t9" });
  const seen = script([[200, { ok: true }]]);
  const r = await C.signOut();
  assert.strictEqual(r.revoked, true);
  assert.strictEqual(seen[0].init.method, "DELETE");
  assert.strictEqual(seen[0].url, S + "/api/v1/tokens/current");
  assert.strictEqual(seen[0].init.headers.Authorization, "Bearer smsgw_x");
  assert.ok(!("token" in local) && !("token_id" in local) && local.server === S);
});

test("signOut clears locally even when the server call fails", async () => {
  Object.assign(local, { server: S, token: "smsgw_x" });
  script([[401, { error: "unauthorized" }]]);
  assert.strictEqual((await C.signOut()).revoked, false);
  assert.ok(!("token" in local));
  Object.assign(local, { token: "smsgw_x" });
  script(["network"]);
  assert.strictEqual((await C.signOut()).revoked, false);
  assert.ok(!("token" in local));
});

test("hostAllowedForSignin: https anywhere, http only localhost / private LAN", () => {
  for (const ok of ["https://sms.example.com", "http://localhost:8080", "http://127.0.0.1:8080", "http://192.168.1.5", "http://10.1.2.3", "http://172.16.0.1", "http://172.31.9.9", "http://[::1]:8080", "http://nas.local"]) {
    assert.ok(C.hostAllowedForSignin(ok), ok);
  }
  for (const bad of ["http://sms.example.com", "http://8.8.8.8", "http://172.32.0.1", "http://172.15.0.1", "http://192.169.1.1", "ftp://localhost", "nonsense", ""]) {
    assert.ok(!C.hostAllowedForSignin(bad), bad);
  }
});

test("label sanitiser", () => {
  assert.strictEqual(C.sanitiseLabel("Chrome on Linux"), "Chrome on Linux");
  assert.strictEqual(C.sanitiseLabel("Evil <script>: Tap YES"), "Evil script Tap YES");
  assert.strictEqual(C.sanitiseLabel("x".repeat(80)).length, 40);
  assert.strictEqual(C.sanitiseLabel("<>"), "Browser");
  assert.strictEqual(C.defaultLabel("Mozilla/5.0 (X11; Linux x86_64) Chrome/120 Safari/537"), "Chrome on Linux");
  assert.strictEqual(C.defaultLabel("Mozilla/5.0 (Windows NT 10) Gecko/2010 Firefox/128"), "Firefox on Windows");
});
