"use strict";
// signin.js against a minimal fake DOM built from signin.html and a fake server: the remembered server, https only, the waiting
// view (number, countdown, Resend, Cancel), the code step with the email-recovery link, done; focus, aria-busy and role=status;
// the poll secret only in storage.session and wiped on completion, cancel and expiry.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const nodeCrypto = require("node:crypto");
const { fakeIndexedDB, fakeStorage, verifyProof } = require("./fakes.js");

const local = {}, session = {};
let granted = true, closed = 0;
const chrome = {
  storage: fakeStorage(local, session),
  permissions: { request: (o, cb) => cb(granted), contains: (o, cb) => cb(true) },
  tabs: { getCurrent: (cb) => cb({ id: 7 }), remove: () => { closed++; } }
};
globalThis.self = { chrome };
const C = require("../src/client.js");
const M = require("../src/signinmodel.js");
const O = require("../src/oauth.js");
const KS = require("../src/keystore.js").make({ indexedDB: fakeIndexedDB() });
C.useKeystore(KS);

const SRC = path.join(__dirname, "..", "src");
const HTML = fs.readFileSync(path.join(SRC, "signin.html"), "utf8");
const JS = fs.readFileSync(path.join(SRC, "signin.js"), "utf8");
const S = "https://sms.example.com";
const START = { request_id: "req1", number_to_match: 47, expires_in: 120, poll_secret: "SECRET1", poll_interval_ms: 2000 };
const settle = async (n = 30) => { for (let i = 0; i < n; i++) { await new Promise((r) => setTimeout(r, 0)); } };
const b64u = (b) => Buffer.from(b).toString("base64url");

// The elements of signin.html (by id), with the properties and methods signin.js uses.
function fakeDocument() {
  const doc = { activeElement: null, els: {} };
  for (const m of HTML.matchAll(/<([a-z0-9]+)\b([^>]*\bid="([^"]+)"[^>]*)>/g)) {
    const attrs = {};
    const el = {
      id: m[3], tag: m[1], hidden: /\shidden(\s|>|$)/.test(m[2] + ">"), disabled: false, readOnly: false, value: "", checked: false,
      textContent: "", className: "", listeners: {},
      setAttribute(k, v) { attrs[k] = String(v); }, removeAttribute(k) { delete attrs[k]; }, getAttribute(k) { return k in attrs ? attrs[k] : null; },
      focus() { doc.activeElement = el; },
      addEventListener(t, f) { (el.listeners[t] = el.listeners[t] || []).push(f); }
    };
    doc.els[m[3]] = el;
  }
  doc.getElementById = (id) => doc.els[id] || null;
  return doc;
}

// A fake server. statusGate: a function returning the next status answer (may be a pending promise).
function server(opts) {
  opts = opts || {};
  const log = [];
  let n = 0;
  globalThis.fetch = async (url, init) => {
    const u = new URL(url), body = init.body ? JSON.parse(init.body) : null;
    log.push({ path: u.pathname, init, body });
    const res = (status, b) => ({ ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => b });
    if (u.pathname === "/oauth/phone/start") { n++; return res(200, Object.assign({}, START, { request_id: "req" + n, poll_secret: "SECRET" + n, number_to_match: n === 1 ? 47 : 63 })); }
    if (u.pathname.endsWith("/status")) { return opts.status ? opts.status(u.pathname) : res(200, { status: "approved", expires_in: 60, resend_in: 0 }); }
    if (u.pathname.endsWith("/complete")) {
      if (opts.totp && !body.code) { return res(200, { totp_required: true, email_recovery: true, challenge: "HALF" }); }
      if (opts.totp && body.code !== "123456") { return res(401, { error: "invalid credentials" }); }
      return res(200, { code: "PHONECODE", expires_in: 60 });
    }
    if (u.pathname === "/oauth/token") {
      const start = log.find((l) => l.path === "/oauth/phone/start").body;
      const ok = b64u(nodeCrypto.createHash("sha256").update(body.code_verifier).digest()) === start.code_challenge &&
        b64u(nodeCrypto.createHash("sha256").update(Buffer.from(body.public_key, "base64url")).digest()) === start.key_thumbprint &&
        body.redirect_uri === "urn:smsgw:phone" && await verifyProof(body.public_key, "POST", "/oauth/token", init.body,
          { "X-Key-Timestamp": init.headers["X-Key-Timestamp"], "X-Key-Signature": init.headers["X-Key-Signature"] });
      return ok ? res(200, { access_token: "smsgw_new", token_type: "key-bound", token_id: "t9", key_thumbprint: start.key_thumbprint }) : res(400, { error: "invalid_grant" });
    }
    if (u.pathname === "/api/v1/auth/login/totp/email-recovery") { return res(202, { ok: true, message: "sent" }); }
    return res(404, { error: "not_found" });
  };
  return log;
}

// Load signin.js into a fresh page; intervals are driven by hand (tick()).
async function page(stored, sess) {
  for (const k of Object.keys(local)) { delete local[k]; } Object.assign(local, stored || {});
  for (const k of Object.keys(session)) { delete session[k]; } Object.assign(session, sess || {});
  const doc = fakeDocument(), intervals = [];
  const ctx = vm.createContext({
    window: { chrome, SGClient: C, SGSigninModel: M, SGKeystore: KS, SGOAuth: O, close: () => { closed++; } },
    document: doc, navigator: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) Chrome/120 Safari/537" },
    setInterval: (f) => { intervals.push(f); return intervals.length; }, clearInterval: (i) => { intervals[i - 1] = null; },
    setTimeout: () => 0, Date, Math, Object, String, Promise
  });
  vm.runInContext(JS, ctx);
  await settle();
  const $ = doc.getElementById;
  return {
    doc, $,
    tick: async (k = 1) => { for (let i = 0; i < k; i++) { intervals.forEach((f) => f && f()); } await settle(); },
    submit: async () => { $("view-form").onsubmit({ preventDefault() {} }); await settle(); },
    type: (id, v) => { $(id).value = v; ($(id).listeners.input || []).forEach((f) => f()); }
  };
}
const visible = (p) => ["view-form", "view-wait", "view-code", "view-failed", "view-done"].filter((v) => !p.$(v).hidden);

test("boot: the remembered server prefills the field and the focus goes to the email or mobile field", async () => {
  server();
  const p = await page({ server: S });
  assert.strictEqual(p.$("server").value, S);
  assert.strictEqual(p.doc.activeElement.id, "identifier");
  assert.deepStrictEqual(visible(p), ["view-form"]);
  const q = await page({});
  assert.strictEqual(q.doc.activeElement.id, "server", "first visit: the server field");
});

test("https only: http:// is refused before any request; an empty identifier too; the reason is in the status line", async () => {
  const log = server();
  const p = await page({});
  p.type("server", "http://sms.example.com"); p.type("identifier", "me@example.com");
  await p.submit();
  assert.strictEqual(log.length, 0);
  assert.strictEqual(p.$("msg").textContent, "Use https://. Plain http:// is not allowed.");
  assert.strictEqual(p.$("msg").hidden, false);
  assert.strictEqual(p.doc.activeElement.id, "server");
  p.type("server", "sms.example.com"); p.type("identifier", "  ");
  await p.submit();
  assert.strictEqual(log.length, 0);
  assert.strictEqual(p.doc.activeElement.id, "identifier");
  assert.match(HTML, /<p id="msg" role="status" aria-live="polite" hidden>/);
});

test("access not granted: back to the form with the reason, no request", async () => {
  const log = server();
  granted = false;
  const p = await page({ server: S });
  p.type("identifier", "me@example.com");
  await p.submit();
  granted = true;
  assert.strictEqual(log.length, 0);
  assert.strictEqual(p.$("msg").textContent, "Access to the server was not granted.");
  assert.deepStrictEqual(visible(p), ["view-form"]);
});

test("happy path: waiting shows the number and the countdown, then done; the secret lives only in storage.session and is wiped", async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const log = server({ status: () => gate });
  const p = await page({ server: S });
  p.type("identifier", "me@example.com");
  await p.submit();
  assert.deepStrictEqual(visible(p), ["view-wait"]);
  assert.strictEqual(p.$("number").textContent, 47);
  assert.strictEqual(p.$("countdown").textContent, "2:00");
  assert.strictEqual(p.$("resend").disabled, true);
  assert.strictEqual(p.$("resend").textContent, "Resend (30 s)");
  assert.strictEqual(p.$("main").getAttribute("aria-busy"), null);
  assert.strictEqual(p.doc.activeElement.id, "title");
  assert.strictEqual(session.phoneSignin.secret, "SECRET1");
  assert.ok(session.phoneSignin.verifier && !JSON.stringify(local).includes("SECRET1") && !JSON.stringify(local).includes(session.phoneSignin.verifier));
  assert.deepStrictEqual(log[0].body.identifier, "me@example.com");
  await p.tick(3);
  assert.strictEqual(p.$("countdown").textContent, "1:57");
  release({ ok: true, status: 200, headers: { get: () => null }, json: async () => ({ status: "approved" }) });
  await settle(60);
  assert.deepStrictEqual(visible(p), ["view-done"]);
  assert.strictEqual(p.doc.activeElement.id, "close");
  assert.match(p.$("msg").textContent, /Signed in/);
  assert.deepStrictEqual(Object.keys(local).sort(), ["bound", "server", "thumbprint", "token", "token_id"]);
  assert.strictEqual(local.token, "smsgw_new");
  assert.ok(await KS.get(local.thumbprint), "the bound key stays");
  assert.deepStrictEqual(session, {}, "the poll secret and verifier are wiped");
});

test("TOTP step: the code field, the email-recovery link when offered, a wrong code, then done", async () => {
  const log = server({ totp: true });
  const p = await page({ server: S });
  p.type("identifier", "me@example.com");
  await p.submit();
  await settle(60);
  assert.deepStrictEqual(visible(p), ["view-code"]);
  assert.strictEqual(p.doc.activeElement.id, "code");
  assert.strictEqual(p.$("lost").hidden, false, "the server offers email recovery");
  p.$("lost-send").onclick(); await settle();
  assert.strictEqual(p.$("lost-sent").hidden, false);
  assert.deepStrictEqual(log.find((l) => l.path.endsWith("email-recovery")).body, { challenge: "HALF" });
  p.$("code").value = "000000";
  p.$("view-code").onsubmit({ preventDefault() {} }); await settle(60);
  assert.deepStrictEqual(visible(p), ["view-code"]);
  assert.strictEqual(p.$("code").getAttribute("aria-invalid"), "true");
  assert.strictEqual(p.$("msg").textContent, "That code was not accepted.");
  assert.strictEqual(p.doc.activeElement.id, "code");
  p.$("code").value = "123456";
  p.$("view-code").onsubmit({ preventDefault() {} }); await settle(60);
  assert.deepStrictEqual(visible(p), ["view-done"]);
  assert.strictEqual(local.token, "smsgw_new");
  assert.deepStrictEqual(session, {});
});

test("cancel: failed view with the focus on Start again, the secret and the unused key wiped; Start again keeps what was typed", async () => {
  server({ status: () => new Promise(() => {}) });
  const p = await page({ server: S });
  p.type("identifier", "me@example.com");
  await p.submit();
  const tp = session.phoneSignin.thumbprint;
  p.$("cancel").onclick(); await settle();
  assert.deepStrictEqual(visible(p), ["view-failed"]);
  assert.strictEqual(p.$("msg").textContent, M.MESSAGES.cancelled);
  assert.strictEqual(p.doc.activeElement.id, "restart");
  assert.deepStrictEqual(session, {});
  assert.strictEqual(await KS.get(tp), null);
  assert.deepStrictEqual(local, { server: S }, "nothing stored");
  p.$("restart").onclick();
  assert.deepStrictEqual(visible(p), ["view-form"]);
  assert.strictEqual(p.$("identifier").value, "me@example.com");
  assert.strictEqual(p.doc.activeElement.id, "start");
});

test("expiry: the countdown runs out, the request is forgotten", async () => {
  server({ status: () => new Promise(() => {}) });
  const p = await page({ server: S });
  p.type("identifier", "me@example.com");
  await p.submit();
  await p.tick(120);
  assert.deepStrictEqual(visible(p), ["view-failed"]);
  assert.strictEqual(p.$("msg").textContent, M.MESSAGES.expired);
  assert.deepStrictEqual(session, {});
});

test("resend after the cooldown: a new start with the same challenge and key, the new number shown", async () => {
  const log = server({ status: () => new Promise(() => {}) });
  const p = await page({ server: S });
  p.type("identifier", "me@example.com");
  await p.submit();
  await p.tick(30);
  assert.strictEqual(p.$("resend").disabled, false);
  assert.strictEqual(p.$("resend").textContent, "Resend");
  p.$("resend").onclick(); await settle();
  const starts = log.filter((l) => l.path === "/oauth/phone/start").map((l) => l.body);
  assert.strictEqual(starts.length, 2);
  assert.deepStrictEqual(starts[1], starts[0], "same identifier, challenge, thumbprint and label");
  assert.strictEqual(p.$("number").textContent, 63);
  assert.strictEqual(p.$("countdown").textContent, "2:00");
  assert.strictEqual(session.phoneSignin.secret, "SECRET2");
  assert.strictEqual(p.$("msg").textContent, M.MESSAGES.resent);
  const polls = log.filter((l) => l.path.endsWith("/status")).map((l) => l.path + " " + l.init.headers["X-Login-Secret"]);
  assert.strictEqual(polls[polls.length - 1], "/oauth/phone/req2/status SECRET2", "polling follows the new request");
});

test("a reload during the wait resumes from storage.session; an expired saved request is wiped", async () => {
  server({ status: () => new Promise(() => {}) });
  const k = await KS.newKey();
  const saved = { server: S, identifier: "me@example.com", id: "reqX", secret: "SX", number: 21, expiresAt: Date.now() + 50000, interval: 2000, thumbprint: k.thumbprint, verifier: O.newVerifier() };
  const p = await page({ server: S }, { phoneSignin: saved });
  assert.deepStrictEqual(visible(p), ["view-wait"]);
  assert.strictEqual(p.$("number").textContent, 21);
  assert.strictEqual(p.$("identifier").value, "me@example.com");
  const q = await page({ server: S }, { phoneSignin: Object.assign({}, saved, { expiresAt: Date.now() - 1000 }) });
  assert.deepStrictEqual(visible(q), ["view-form"]);
  assert.deepStrictEqual(session, {});
});
