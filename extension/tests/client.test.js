"use strict";
const test = require("node:test");
const assert = require("node:assert");

const { fakeIndexedDB, fakeStorage } = require("./fakes.js");

// client.js picks `self.chrome` at load time; give it a stub with in-memory storage. Every config is key-bound.
const store = { server: "https://sms.example.com", token: "tok", bound: true };
globalThis.self = { chrome: { storage: fakeStorage(store, {}) } };
const C = require("../src/client.js");
const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
C.useKeystore(KS);
test.before(async () => { store.thumbprint = (await KS.newKey()).thumbprint; });

function fakeFetch(status, body, seen) {
  globalThis.fetch = async (url, init) => {
    if (init.headers && !init.headers["X-Key-Signature"]) { throw new Error("a request without a key proof"); }
    if (seen) { seen.url = url; seen.init = init; }
    if (status === 0) { throw new TypeError("network"); }
    return { ok: status >= 200 && status < 300, status, json: async () => { if (body === undefined) { throw new Error("no body"); } return body; } };
  };
}

test("normaliseServer", () => {
  assert.strictEqual(C.normaliseServer("sms.example.com"), "https://sms.example.com");
  assert.strictEqual(C.normaliseServer("  https://sms.example.com/// "), "https://sms.example.com");
  assert.strictEqual(C.normaliseServer("https://sms.example.com/app/x?y=1"), "https://sms.example.com");
  assert.strictEqual(C.normaliseServer("http://localhost:8080/"), "http://localhost:8080", "kept so serverProblem can refuse it by name");
  assert.strictEqual(C.normaliseServer("HTTPS://SMS.Example.COM:8443/path?q=1#f"), "https://sms.example.com:8443");
  assert.strictEqual(C.normaliseServer(""), "");
  assert.strictEqual(C.normaliseServer(null), "");
});

test("messagesPath asks for the newest page first", () => {
  assert.strictEqual(C.messagesPath("+61412345678"), "/api/v1/messages?conversation=%2B61412345678&order=desc&limit=50");
  assert.strictEqual(C.messagesPath("a b", 20), "/api/v1/messages?conversation=a%20b&order=desc&limit=20");
  assert.strictEqual(C.messagesPath("+61", 50, "c/1+2"), "/api/v1/messages?conversation=%2B61&order=desc&limit=50&after=c%2F1%2B2");
});

test("messages() sends order=desc with the bearer token", async () => {
  const seen = {};
  fakeFetch(200, { messages: [], next_cursor: null }, seen);
  await C.messages("+61412345678", 50, "cur");
  assert.ok(seen.url.startsWith("https://sms.example.com/api/v1/messages?"));
  assert.ok(seen.url.includes("order=desc") && seen.url.includes("after=cur"));
  assert.strictEqual(seen.init.headers.Authorization, "Bearer tok");
  assert.strictEqual(seen.init.credentials, "omit");
});

test("error mapping: network, auth, api", async () => {
  fakeFetch(0);
  await assert.rejects(C.conversations(), (e) => e.kind === "network");
  fakeFetch(401, { error: "unauthorized" });
  await assert.rejects(C.conversations(), (e) => e.kind === "auth" && e.status === 401 && /Sign in again/.test(e.message));
  fakeFetch(400, { error: "bad_number" });
  await assert.rejects(C.send("x", "y"), (e) => e.kind === "api" && e.code === "bad_number" && /valid phone number/.test(e.message));
  fakeFetch(502, undefined);
  await assert.rejects(C.conversations(), (e) => e.kind === "api" && e.code === "502");
});

test("setup error without settings", async () => {
  const saved = Object.assign({}, store); delete store.token;
  await assert.rejects(C.conversations(), (e) => e.kind === "setup");
  Object.assign(store, saved);
});

test("describe codes", () => {
  assert.match(C.describe(400, "empty_text"), /Type a message/);
  assert.match(C.describe(400, "text_too_long"), /1600/);
  assert.match(C.describe(429, "x"), /Too many/);
  assert.strictEqual(C.describe(409, "no_connected_device", { detail: "Phone asleep." }), "Phone asleep.");
  assert.match(C.describe(500, "boom"), /\(boom\)/);
});

test("inflight ignores a second call while the first is pending, then allows another", async () => {
  let calls = 0, release;
  const gate = new Promise((r) => { release = r; });
  const f = C.inflight(async () => { calls++; await gate; return "done"; });
  const a = f(), b = f(), c = f();
  assert.strictEqual(await b, undefined);
  assert.strictEqual(await c, undefined);
  release();
  assert.strictEqual(await a, "done");
  assert.strictEqual(calls, 1);
  assert.strictEqual(await f(), "done");
  assert.strictEqual(calls, 2);
});

test("inflight releases after a rejection", async () => {
  let n = 0;
  const f = C.inflight(async () => { n++; throw new Error("x"); });
  await assert.rejects(f());
  await assert.rejects(f());
  assert.strictEqual(n, 2);
});

test("normaliseServer: scheme only, other schemes and no host give an empty string", () => {
  for (const bad of ["https://", "http://", "https:", "https:///", "ftp://x.example", "file:///etc/passwd", "://", "   "]) {
    assert.strictEqual(C.normaliseServer(bad), "", JSON.stringify(bad));
  }
  assert.strictEqual(C.normaliseServer("HTTPS://Sms.Example.com/"), "https://sms.example.com");
});

test("serverProblem: https only, plain http refused everywhere (localhost and private networks too)", () => {
  for (const ok of ["https://sms.example.com", "https://localhost:8443", "https://192.168.1.5"]) { assert.strictEqual(C.serverProblem(ok), "", ok); }
  for (const bad of ["http://sms.example.com", "http://localhost:8080", "http://127.0.0.1", "http://[::1]:8080", "http://192.168.1.5", "http://nas.local"]) {
    assert.strictEqual(C.serverProblem(bad), "Use https://. Plain http:// is not allowed.", bad);
  }
  for (const bad of ["", "garbage", "ftp://x.example"]) { assert.match(C.serverProblem(bad), /Enter the server address/, bad); }
  // the sign-in field: what the user types -> normalise -> check
  const field = (s) => { const n = C.normaliseServer(s); return C.serverProblem(n) || n; };
  assert.strictEqual(field("sms.example.com"), "https://sms.example.com");
  assert.strictEqual(field(" https://Sms.Example.com/app/?x=1 "), "https://sms.example.com");
  assert.strictEqual(field("http://sms.example.com"), "Use https://. Plain http:// is not allowed.");
  assert.strictEqual(field("http://localhost:8080"), "Use https://. Plain http:// is not allowed.");
});

test("call() refuses a stored plain-http server before any request", async () => {
  const saved = Object.assign({}, store); store.server = "http://localhost:8080";
  let called = false; globalThis.fetch = async () => { called = true; };
  await assert.rejects(C.conversations(), (e) => e.kind === "setup" && /Plain http/.test(e.message));
  assert.ok(!called);
  Object.assign(store, saved);
});

test("label sanitiser and default label", () => {
  assert.strictEqual(C.sanitiseLabel("Chrome on Linux"), "Chrome on Linux");
  assert.strictEqual(C.sanitiseLabel("Evil <script>: Tap YES"), "Evil script Tap YES");
  assert.strictEqual(C.sanitiseLabel("x".repeat(80)).length, 40);
  assert.strictEqual(C.sanitiseLabel("<>"), "Browser");
  assert.strictEqual(C.defaultLabel("Mozilla/5.0 (X11; Linux x86_64) Chrome/120 Safari/537"), "Chrome on Linux");
  assert.strictEqual(C.defaultLabel("Mozilla/5.0 (Windows NT 10) Gecko/2010 Firefox/128"), "Firefox on Windows");
});

test("messageText: MMS shows subject and attachment count, SMS its body", () => {
  assert.strictEqual(C.messageText({ body: "hi" }), "hi");
  assert.strictEqual(C.messageText({ kind: "mms", body: "", attachments: [{}, {}] }), "[Picture message: 2 attachments]");
  assert.strictEqual(C.messageText({ kind: "mms", subject: "Beach", body: "look", attachments: [{}] }), "Beach\n[Picture message: 1 attachment]\nlook");
  assert.strictEqual(C.messageText({ kind: "mms" }), "[Picture message]");
});

test("send() adds device_id and sim only when given", async () => {
  const seen = {};
  fakeFetch(202, { jobs: [] }, seen);
  await C.send("+61412345678", "hi");
  assert.deepStrictEqual(JSON.parse(seen.init.body), { to: "+61412345678", text: "hi" });
  await C.send("+61412345678", "hi", { device_id: "d1", sim: 2 });
  assert.deepStrictEqual(JSON.parse(seen.init.body), { to: "+61412345678", text: "hi", device_id: "d1", sim: 2 });
});
