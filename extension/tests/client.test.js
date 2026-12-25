"use strict";
const test = require("node:test");
const assert = require("node:assert");

// client.js picks `self.chrome` at load time; give it a stub with in-memory storage.
const store = { server: "https://sms.example.com", token: "tok" };
globalThis.self = {
  chrome: { storage: { local: { get: (k, cb) => cb(Object.assign({}, store)), set: (v, cb) => { Object.assign(store, v); cb && cb(); } } } }
};
const C = require("../src/client.js");

function fakeFetch(status, body, seen) {
  globalThis.fetch = async (url, init) => {
    if (seen) { seen.url = url; seen.init = init; }
    if (status === 0) { throw new TypeError("network"); }
    return { ok: status >= 200 && status < 300, status, json: async () => { if (body === undefined) { throw new Error("no body"); } return body; } };
  };
}

test("normaliseServer", () => {
  assert.strictEqual(C.normaliseServer("sms.example.com"), "https://sms.example.com");
  assert.strictEqual(C.normaliseServer("  https://sms.example.com/// "), "https://sms.example.com");
  assert.strictEqual(C.normaliseServer("https://sms.example.com/app/x?y=1"), "https://sms.example.com");
  assert.strictEqual(C.normaliseServer("http://localhost:8080/"), "http://localhost:8080");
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
  await assert.rejects(C.conversations(), (e) => e.kind === "auth" && e.status === 401 && /token was rejected/.test(e.message));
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

test("serverProblem: https anywhere, plain http only for localhost and private hosts", () => {
  for (const ok of ["https://sms.example.com", "http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080", "http://192.168.1.5", "http://10.0.0.2", "http://172.16.3.4", "http://nas.local"]) {
    assert.strictEqual(C.serverProblem(ok), "", ok);
  }
  for (const bad of ["http://sms.example.com", "http://8.8.8.8", "http://172.32.0.1", "http://192.169.0.1", "", "garbage"]) {
    assert.ok(C.serverProblem(bad), bad);
  }
  assert.match(C.serverProblem("http://sms.example.com"), /Plain http/);
});

test("call() refuses a stored plain-http public server before any request", async () => {
  const saved = Object.assign({}, store); store.server = "http://sms.example.com";
  let called = false; globalThis.fetch = async () => { called = true; };
  await assert.rejects(C.conversations(), (e) => e.kind === "setup" && /Plain http/.test(e.message));
  assert.ok(!called);
  Object.assign(store, saved);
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
