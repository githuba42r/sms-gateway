"use strict";
// The extension must work entirely inside the server's allow-list for extension tokens (spec 2026-12-26 section 6.3).
// A static scan of src/ for every API path it can call, plus a dynamic run of every token-authenticated client function.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const { fakeIndexedDB, fakeStorage, scriptFetch } = require("./fakes.js");

const ALLOWED = [
  ["POST", /^\/api\/v1\/messages$/],
  // Roadmap E1: stage one picture for an MMS (raw body, the proof over its bytes; client.uploadPicture), then POST messages with
  // its id in `attachments`. No DELETE/GET of attachments, no ?thumb_of= (the server refuses those for extension tokens).
  ["POST", /^\/api\/v1\/attachments$/],
  ["GET", /^\/api\/v1\/messages$/],
  ["GET", /^\/api\/v1\/messages\/[^/?]+$/],
  ["GET", /^\/api\/v1\/conversations$/],
  ["GET", /^\/api\/v1\/contacts$/],
  ["GET", /^\/api\/v1\/devices$/],
  // Spec 8.2: the live stream, for extension tokens filtered server-side to contacts.synced / contacts.changed only. The popup
  // holds it (fetch + ReadableStream, key proof at connect) while open, to refresh the contact cache (live.js, client.openEvents).
  ["GET", /^\/api\/v1\/events$/],
  ["DELETE", /^\/api\/v1\/tokens\/current$/]
];
const allowed = (method, p) => ALLOWED.some(([m, re]) => m === method && re.test(p.split("?")[0]));
// Public sign-in routes (no token): the phone-approval routes of spec section 9.1 (start, <id>/status, <id>/complete: the
// literals are "/oauth/phone/start" and the "/oauth/phone/" prefix of the other two, see phoneoauth.js) and the token exchange.
// The browser-window /oauth/authorize route is gone (user ruling: every sign-in is approved on the phone).
const PUBLIC = /^\/oauth\/(token|phone\/start|phone\/)$/;
// "Lost your authenticator?" on the code step: the web login's email-recovery route, with the half-login challenge (public too).
const EMAIL_RECOVERY = "/api/v1/auth/login/totp/email-recovery";

const src = path.join(__dirname, "..", "src");
const files = fs.readdirSync(src).filter((f) => f.endsWith(".js"));
const text = Object.fromEntries(files.map((f) => [f, fs.readFileSync(path.join(src, f), "utf8")]));

test("static: every API path literal in src/ is allow-listed or a public sign-in route", () => {
  let n = 0;
  for (const [f, t] of Object.entries(text)) {
    for (const m of t.matchAll(/"(\/(?:api|oauth)\/[^"]*)"/g)) {
      n++;
      const p = m[1];
      if (PUBLIC.test(p) || p === EMAIL_RECOVERY) { continue; }
      const base = p.split("?")[0].replace(/\/$/, "/x");   // "/api/v1/messages/" + id
      assert.ok(ALLOWED.some(([, re]) => re.test(base)), f + ": " + p + " is not in the extension-token allow-list");
    }
  }
  assert.ok(n >= 8, "the scan found the client's paths");
  assert.ok(!Object.values(text).some((t) => t.replace(EMAIL_RECOVERY, "").includes("/api/v1/auth/")), "no web phone or password sign-in calls in the extension");
  assert.ok(!Object.values(text).some((t) => /\/oauth\/authorize/.test(t)), "no browser-window authorize route");
  const po = text["phoneoauth.js"];
  assert.ok(po.includes('"/oauth/phone/start"') && /"\/oauth\/phone\/" \+ encodeURIComponent\(id\) \+ "\/status"/.test(po) &&
    /"\/oauth\/phone\/" \+ encodeURIComponent\(id\) \+ "\/complete"/.test(po), "the three public phone routes");
});

test("static: token calls use only allow-listed method + path pairs, and only client.js talks to the network", () => {
  const calls = [...text["client.js"].matchAll(/\bcall(?:With)?\((?:\w+, )?"([A-Z]+)", ("[^"]*"|messagesPath)/g)];
  assert.ok(calls.length >= 7);
  for (const c of calls) {
    const p = c[2] === "messagesPath" ? "/api/v1/messages" : c[2].slice(1, -1).replace(/\/$/, "/x");
    assert.ok(allowed(c[1], p), c[0]);
  }
  for (const [f, t] of Object.entries(text)) {
    if (f !== "client.js") { assert.ok(!/\bfetch\(|XMLHttpRequest|EventSource|WebSocket/.test(t), f + " makes its own requests"); }
  }
});

test("dynamic: every token-authenticated client function stays inside the allow-list; a send is text + attachments only", async () => {
  const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
  const local = { server: "https://sms.example.com", token: "smsgw_t", bound: true, thumbprint: (await KS.newKey()).thumbprint };
  globalThis.self = { chrome: { storage: fakeStorage(local, {}) } };
  const C = require("../src/client.js");
  C.useKeystore(KS);
  const seen = scriptFetch([[200, { id: "a1", messages: [], conversations: [], contacts: [], devices: [], jobs: [], ok: true }]]);
  await C.send("+61412345678", "hi", { device_id: "d1", sim: 1 });
  const P = require("../src/pictures.js");
  const up = await C.uploadPicture(new Uint8Array([0xff, 0xd8, 0xff, 1]), "image/jpeg", "a.jpg");
  const b = P.sendBody("+61412345678", "", [up.id], { device_id: "d1" });
  await C.send(b.to, b.text, b);
  await C.devices(); await C.conversations(); await C.messages("+61412345678", 50, "c"); await C.contactsPage("", '"e1"'); await C.job("j/1");
  await C.openEvents(new AbortController().signal);
  await C.signOut();
  assert.strictEqual(seen.length, 10);
  for (const s of seen) {
    const u = new URL(s.url);
    assert.ok(allowed(s.init.method, u.pathname), s.init.method + " " + u.pathname);
    assert.ok(!u.search.includes("thumb_of"), "no thumbnail uploads");
  }
  assert.deepStrictEqual(Object.keys(JSON.parse(seen[0].init.body)).sort(), ["device_id", "sim", "text", "to"], "a plain text send");
  assert.strictEqual(new URL(seen[1].url).pathname, "/api/v1/attachments");
  assert.deepStrictEqual(Object.keys(JSON.parse(seen[2].init.body)).sort(), ["attachments", "device_id", "text", "to"], "no subject");
  for (const s of seen) { if (s.init.body && typeof s.init.body === "string") { assert.ok(!("subject" in JSON.parse(s.init.body))); } }
});
