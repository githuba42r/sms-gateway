const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create } = require(path.join(__dirname, "../../../smsgw/web/static/api.js"));

function resp(status, body) {
  return { status, ok: status >= 200 && status < 300,
           text: () => Promise.resolve(body === undefined ? "" : JSON.stringify(body)),
           json: () => Promise.resolve(body) };
}

// routes: function(url, opts, calls) -> response | throws
function harness(isPublic, handler) {
  const calls = [], redirects = [];
  const fetch = (url, opts) => { calls.push({ url, opts }); try { return Promise.resolve(handler(url, opts, calls)); } catch (e) { return Promise.reject(e); } };
  const layer = create({ fetch, redirect: (u) => redirects.push(u), isPublicPage: () => isPublic });
  return { layer, calls, redirects };
}

test("public page: login posts with no CSRF header and never fetches a token", async () => {
  const h = harness(true, (url) => url === "/api/v1/auth/csrf" ? resp(401, { error: "authentication required" }) : resp(200, { csrf_token: "x" }));
  const r = await h.layer.api("POST", "/api/v1/auth/login", { username: "a", password: "b" });
  assert.strictEqual(r.status, 200);
  assert.strictEqual(h.calls.length, 1);
  assert.strictEqual(h.calls[0].url, "/api/v1/auth/login");
  assert.ok(!("X-CSRF-Token" in h.calls[0].opts.headers));
  assert.deepStrictEqual(h.redirects, []);
});

test("public page: a 401 is a plain result, no redirect", async () => {
  const h = harness(true, () => resp(401, { error: "invalid credentials" }));
  const r = await h.layer.api("POST", "/api/v1/auth/login", {});
  assert.strictEqual(r.status, 401);
  assert.deepStrictEqual(h.redirects, []);
});

test("session page: token fetched once, cached, sent as header", async () => {
  const h = harness(false, (url) => url === "/api/v1/auth/csrf" ? resp(200, { csrf_token: "T1" }) : resp(200, { ok: true }));
  await h.layer.api("POST", "/api/v1/tokens", {});
  await h.layer.api("DELETE", "/api/v1/tokens/1");
  assert.strictEqual(h.calls.filter((c) => c.url === "/api/v1/auth/csrf").length, 1);
  const writes = h.calls.filter((c) => c.url !== "/api/v1/auth/csrf");
  assert.strictEqual(writes.length, 2);
  writes.forEach((c) => assert.strictEqual(c.opts.headers["X-CSRF-Token"], "T1"));
});

test("GET never fetches a token", async () => {
  const h = harness(false, () => resp(200, { devices: [] }));
  await h.layer.api("GET", "/api/v1/devices");
  assert.strictEqual(h.calls.length, 1);
});

test("403 csrf error refetches the token once and retries once", async () => {
  let n = 0, tokens = 0;
  const h = harness(false, (url, opts) => {
    if (url === "/api/v1/auth/csrf") { tokens++; return resp(200, { csrf_token: "T" + tokens }); }
    n++;
    return opts.headers["X-CSRF-Token"] === "T2" ? resp(200, { ok: true }) : resp(403, { error: "invalid CSRF token" });
  });
  const r = await h.layer.api("POST", "/api/v1/messages", {});
  assert.strictEqual(r.status, 200);
  assert.strictEqual(tokens, 2);
  assert.strictEqual(n, 2);
});

test("persistent 403 csrf is not retried forever", async () => {
  let writes = 0;
  const h = harness(false, (url) => { if (url === "/api/v1/auth/csrf") { return resp(200, { csrf_token: "T" }); } writes++; return resp(403, { error: "invalid CSRF token" }); });
  const r = await h.layer.api("POST", "/x", {});
  assert.strictEqual(r.status, 403);
  assert.strictEqual(writes, 2);
});

test("session page: 401 redirects to /login (read and write, incl. token fetch)", async () => {
  const h = harness(false, () => resp(401, { error: "authentication required" }));
  await h.layer.api("GET", "/api/v1/devices");
  assert.deepStrictEqual(h.redirects, ["/login"]);
  const h2 = harness(false, () => resp(401, { error: "authentication required" }));
  const r = await h2.layer.api("POST", "/api/v1/tokens", {});
  assert.ok(h2.redirects.includes("/login"));
  assert.strictEqual(r.ok, false);          // resolved, not an unhandled rejection
});

test("network failure resolves {status:0, ok:false, data:null}", async () => {
  const h = harness(false, () => { throw new TypeError("Failed to fetch"); });
  assert.deepStrictEqual(await h.layer.api("GET", "/api/v1/devices"), { status: 0, ok: false, data: null });
  assert.deepStrictEqual(await h.layer.api("POST", "/api/v1/tokens", {}), { status: 0, ok: false, data: null });
  const hp = harness(true, () => { throw new TypeError("Failed to fetch"); });
  assert.deepStrictEqual(await hp.layer.api("POST", "/api/v1/auth/login", {}), { status: 0, ok: false, data: null });
});

test("non-JSON error body gives data:null without throwing", async () => {
  const h = harness(false, () => ({ status: 502, ok: false, text: () => Promise.resolve("<html>bad gateway"), json: () => Promise.reject(new Error("x")) }));
  assert.deepStrictEqual(await h.layer.api("GET", "/x"), { status: 502, ok: false, data: null });
});

test("401 from the token fetch redirects and the write is never sent", async () => {
  const h = harness(false, () => resp(401, { error: "authentication required" }));
  const r = await h.layer.api("POST", "/api/v1/tokens", {});
  assert.deepStrictEqual(h.redirects, ["/login"]);
  assert.strictEqual(h.calls.length, 1);
  assert.strictEqual(h.calls[0].url, "/api/v1/auth/csrf");
  assert.strictEqual(r.status, 401);
});

test("non-JSON token response yields the real HTTP status, not 0", async () => {
  const h = harness(false, () => ({ status: 502, ok: false, text: () => Promise.resolve("<html>"), json: () => Promise.reject(new Error("bad json")) }));
  const r = await h.layer.api("POST", "/api/v1/tokens", {});
  assert.deepStrictEqual(r, { status: 502, ok: false, data: null });
  assert.strictEqual(h.calls.length, 1);
  const h2 = harness(false, (url) => url === "/api/v1/auth/csrf" ? { status: 200, ok: true, json: () => Promise.reject(new Error("bad")) } : resp(200, {}));
  const r2 = await h2.layer.api("POST", "/x", {});     // 200 with an unusable token body: reported, write not sent
  assert.deepStrictEqual(r2, { status: 200, ok: false, data: null });
  assert.strictEqual(h2.calls.length, 1);
});

// ---- which pages count as public (no session, no CSRF) ----
const SGApi = require(path.join(__dirname, "../../../smsgw/web/static/api.js"));

test("public-page rule: exactly the sign-in, setup, signup and emailed-link pages", () => {
  assert.deepStrictEqual([...SGApi.PUBLIC_PAGES].sort(),
    ["invite", "login", "password-reset", "setup", "signup", "totp-recover", "verify-email"]);
  for (const p of SGApi.PUBLIC_PAGES) { assert.ok(SGApi.isPublic(p), p); }
});

test("public-page rule: every session page still sends CSRF", () => {
  const session = ["home", "conversation", "devices", "pair", "webhooks", "tokens", "security", "admin-accounts",
    "admin-fcm", "admin-firebase-guide", "admin-email", "admin-users", "", undefined, null, "Invite", "invite/x"];
  for (const p of session) { assert.strictEqual(SGApi.isPublic(p), false, String(p)); }
});

test("a session page (not public) fetches a CSRF token before a write; a link page does not", async () => {
  const sess = harness(false, (url) => url === "/api/v1/auth/csrf" ? resp(200, { csrf_token: "T" }) : resp(200, {}));
  await sess.layer.api("POST", "/api/v1/account/email", {});
  assert.strictEqual(sess.calls[1].opts.headers["X-CSRF-Token"], "T");
  const link = harness(SGApi.isPublic("invite"), () => resp(200, {}));
  await link.layer.api("POST", "/api/v1/auth/invite/accept", { token: "t" });
  assert.strictEqual(link.calls.length, 1);
  assert.ok(!("X-CSRF-Token" in link.calls[0].opts.headers));
});
