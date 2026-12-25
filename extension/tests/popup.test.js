"use strict";
// The popup's contact flow end to end with a tiny fake DOM: popup.html's scripts run in a vm context (as in the browser: no
// require, globals on window) against fake storage, IndexedDB, permissions and a scripted server with a held SSE stream.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { fakeIndexedDB, fakeStorage } = require("./fakes.js");

const SRC = path.join(__dirname, "..", "src");
const S = "https://sms.example.com";
const tick = (ms) => new Promise((ok) => setTimeout(ok, ms || 2));
async function until(fn, what) { for (let i = 0; i < 500; i++) { if (fn()) { return; } await tick(2); } assert.fail("timed out: " + what); }

function fakeDocument(html) {
  const doc = { activeElement: null, byId: {} };
  function el(tag, id) {
    const e = { tagName: tag, id: id || "", hidden: false, value: "", disabled: false, children: [], attrs: {}, dataset: {}, className: "", listeners: {},
      scrollTop: 0, scrollHeight: 0, _text: "",
      classList: { toggle() {}, add() {}, remove() {} },
      setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
      removeAttribute(k) { delete this.attrs[k]; },
      append(...c) { this.children.push(...c.flatMap((x) => (x && x.frag ? x.children : [x]))); },
      prepend(...c) { this.children.unshift(...c.flatMap((x) => (x && x.frag ? x.children : [x]))); },
      addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
      focus() { doc.activeElement = this; }, blur() {}
    };
    Object.defineProperty(e, "textContent", {
      get() { return typeof this._text === "string" ? this._text + this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join("") : ""; },
      set(v) { this._text = String(v); this.children = []; }
    });
    return e;
  }
  for (const m of html.matchAll(/<(\w+)\b([^>]*?)\bid="([^"]+)"([^>]*)>/g)) {
    const e = el(m[1], m[3]);
    e.hidden = /\bhidden\b/.test(m[2] + m[4]);
    doc.byId[m[3]] = e;
  }
  doc.getElementById = (id) => doc.byId[id] || null;
  doc.createElement = (t) => el(t);
  doc.createDocumentFragment = () => Object.assign(el("#fragment"), { frag: true });
  return doc;
}
const textOf = (e) => e.textContent;

const BOOK1 = [{ id: "c1", name: "Alice Zebra", numbers: [{ number: "+61400111222", label: "mobile" }], notes: "n", device_id: "d1" }];
const BOOK2 = BOOK1.concat([{ id: "c2", name: "Bob Quokka", numbers: [{ number: "+61400333444" }] }]);

// A scripted server. book/etag can change; events are pushed into the open stream with emit().
function makeServer() {
  const srv = { book: BOOK1, etag: '"v1"', synced: { d1: { last_complete_ts: 1766700000, count: 1 } }, calls: [], streams: [], eventsStatus: 200 };
  const te = new TextEncoder();
  srv.fetch = async (url, init) => {
    const u = new URL(url), h = init.headers || {};
    srv.calls.push({ path: u.pathname + u.search, inm: h["If-None-Match"] || null, signal: init.signal });
    assert.ok(h["X-Key-Signature"], "every request carries the key proof");
    const hdrs = (o) => ({ get: (k) => (o || {})[k] || null });
    const json = (status, body, extra) => ({ ok: status >= 200 && status < 300, status, headers: hdrs(extra), json: async () => { if (body === undefined) { throw new Error("none"); } return body; } });
    if (u.pathname === "/api/v1/conversations") {
      return json(200, { conversations: [{ address: "+61400111222", last_ts_ms: 1, count: 3 }, { address: "+61400333444", last_ts_ms: 2, count: 1 }] });
    }
    if (u.pathname === "/api/v1/devices") { return json(200, { devices: [] }); }
    if (u.pathname === "/api/v1/contacts") {
      if (h["If-None-Match"] === srv.etag) { return json(304, undefined, { ETag: srv.etag }); }
      return json(200, { contacts: srv.book, synced: srv.synced, next_cursor: null }, { ETag: srv.etag });
    }
    if (u.pathname === "/api/v1/events") {
      if (srv.eventsStatus !== 200) { return json(srv.eventsStatus, { error: "extension_token_route_not_allowed" }); }
      let ctl;
      const body = new ReadableStream({ start(c) { ctl = c; c.enqueue(te.encode("retry: 3000\n: connected\n\nevent: ping\ndata: {}\n\n")); } });
      init.signal.addEventListener("abort", () => { try { ctl.error(new DOMException("aborted", "AbortError")); } catch (e) { /* closed */ } });
      const s = { emit: (name, data) => ctl.enqueue(te.encode("event: " + name + "\ndata: " + JSON.stringify(data) + "\n\n")), signal: init.signal };
      srv.streams.push(s);
      return { ok: true, status: 200, headers: hdrs({}), body };
    }
    return json(404, { error: "not_found" });
  };
  return srv;
}

async function openPopup(local, idb, srv) {
  const html = fs.readFileSync(path.join(SRC, "popup.html"), "utf8");
  const document = fakeDocument(html), changed = [], winListeners = {};
  const storage = fakeStorage(local, {});
  storage.onChanged = { addListener: (f) => changed.push(f) };
  const chrome = { storage, permissions: { contains: (o, cb) => cb(true) }, tabs: { create() {} }, runtime: { getURL: (p) => p, openOptionsPage() {} } };
  const win = {
    document, chrome, indexedDB: idb, crypto: globalThis.crypto, fetch: srv.fetch, console,
    TextEncoder, TextDecoder, URL, URLSearchParams, AbortController, ReadableStream, DOMException, btoa, atob, setTimeout, clearTimeout, Date, Math, JSON, Promise,
    addEventListener: (t, f) => { (winListeners[t] = winListeners[t] || []).push(f); }, close() {}
  };
  win.window = win; win.self = win;
  vm.createContext(win);
  for (const m of html.matchAll(/<script src="([a-z]+\.js)"><\/script>/g)) {
    vm.runInContext(fs.readFileSync(path.join(SRC, m[1]), "utf8"), win, { filename: m[1] });
  }
  const $ = (id) => document.getElementById(id);
  return { win, $, document, fire: (t) => (winListeners[t] || []).forEach((f) => f()), changed, KS: win.SGKeystore, CC: win.SGContactCache, C: win.SGClient };
}

async function signedInProfile() {
  // A profile signed in once: key in IndexedDB, token in storage.local; a first popup fills the cache.
  const idb = fakeIndexedDB(), local = {};
  const srv = makeServer();
  const p = await openPopup(local, idb, srv);
  const k = await p.KS.newKey();
  Object.assign(local, { server: S, token: "smsgw_p", token_id: "tk1", bound: true, thumbprint: k.thumbprint });
  return { idb, local, srv };
}
const contactCalls = (srv) => srv.calls.filter((c) => c.path.startsWith("/api/v1/contacts"));

test("popup: first open fetches the book once; a later open within 10 minutes uses the cache with no contacts request", async () => {
  const { idb, local, srv } = await signedInProfile();
  const p1 = await openPopup(local, idb, srv);
  await until(() => local.contacts_cache, "the cache is written");
  assert.deepStrictEqual(contactCalls(srv).map((c) => c.inm), [null]);
  p1.fire("pagehide");
  assert.ok(!JSON.stringify(local).includes("Alice"), "storage holds ciphertext only");

  srv.calls.length = 0;
  const p2 = await openPopup(local, idb, srv);
  await until(() => srv.streams.length === 2, "the live stream opens");
  p2.$("tab-list").onclick();
  await until(() => p2.$("convs").children.length === 2, "the list draws");
  assert.match(textOf(p2.$("convs").children[0]), /^Alice Zebra\+61400111222/, "the name comes from the cache");
  assert.strictEqual(contactCalls(srv).length, 0, "no per-open download");
  p2.fire("pagehide");
  assert.strictEqual(srv.streams[1].signal.aborted, true, "closing the popup aborts the stream");
});

test("popup: a cache older than 10 minutes is revalidated with If-None-Match; a 304 only bumps the fetch time", async () => {
  const { idb, local, srv } = await signedInProfile();
  const p1 = await openPopup(local, idb, srv);
  await until(() => local.contacts_cache, "cached");
  p1.fire("pagehide");
  const ct = local.contacts_cache.ct;
  local.contacts_cache = Object.assign({}, local.contacts_cache, { fetched: Date.now() - 11 * 60 * 1000 });
  srv.calls.length = 0;
  const p2 = await openPopup(local, idb, srv);
  await until(() => contactCalls(srv).length === 1 && Date.now() - local.contacts_cache.fetched < 5000, "revalidated");
  assert.strictEqual(contactCalls(srv)[0].inm, '"v1"');
  assert.strictEqual(local.contacts_cache.ct, ct);
  p2.fire("pagehide");
});

test("popup: Refresh contacts shows busy, then 'Contacts are up to date' / 'Contacts updated <time> (N)'; names redraw in place", async () => {
  const { idb, local, srv } = await signedInProfile();
  const p = await openPopup(local, idb, srv), btn = p.$("refresh-contacts");
  await until(() => local.contacts_cache && srv.streams.length, "ready");
  p.$("tab-list").onclick();
  await until(() => p.$("convs").children.length === 2, "list");
  assert.match(textOf(p.$("convs").children[1]), /^\+61400333444/, "Bob is not known yet");
  const run = btn.onclick();
  await until(() => btn.getAttribute("aria-busy") === "true" || p.$("status").textContent, "busy");
  await run; await until(() => p.$("status").textContent, "status");
  assert.strictEqual(p.$("status").textContent, "Contacts are up to date");
  assert.strictEqual(btn.disabled, false); assert.strictEqual(btn.getAttribute("aria-busy"), null);
  srv.book = BOOK2; srv.etag = '"v2"';
  await btn.onclick(); await until(() => /updated/.test(p.$("status").textContent), "updated");
  assert.match(p.$("status").textContent, /^Contacts updated .+ \(2\)$/);
  assert.match(textOf(p.$("convs").children[1]), /^Bob Quokka\+61400333444/, "the open list relabelled without a reload");
  assert.ok(!contactCalls(srv).some((c) => /device|ring/.test(c.path)), "only GET /api/v1/contacts: the phone is not rung");
  p.fire("pagehide");
});

test("popup: no contacts on the server yet says so", async () => {
  const { idb, local, srv } = await signedInProfile();
  srv.book = []; srv.synced = {};
  const p = await openPopup(local, idb, srv);
  await until(() => local.contacts_cache, "ready");
  await p.$("refresh-contacts").onclick();
  await until(() => p.$("status").textContent, "status");
  assert.strictEqual(p.$("status").textContent, "No contacts synced yet from your phone");
  p.fire("pagehide");
});

test("popup: contacts.synced on the live stream refreshes and redraws the thread title; forgotten wipes the cache first", async () => {
  const { idb, local, srv } = await signedInProfile();
  const p = await openPopup(local, idb, srv);
  await until(() => local.contacts_cache && srv.streams.length, "ready");
  p.$("tab-list").onclick();
  await until(() => p.$("convs").children.length === 2, "list");
  p.$("convs").children[1].children[0].onclick();   // open Bob's thread (unknown name)
  await until(() => p.$("thread-title").textContent === "+61400333444", "thread");
  srv.book = BOOK2; srv.etag = '"v2"';
  srv.streams[0].emit("contacts.synced", { device_id: "d1", last_complete_ts: 1766800000, count: 2 });
  await until(() => p.$("thread-title").textContent === "Bob Quokka", "the title updates in place");
  assert.strictEqual(p.$("thread-number").textContent, "+61400333444");
  const before = local.contacts_cache.iv;
  let wiped = false;
  p.CC.onChange((e) => { if (e === null) { wiped = true; } });
  srv.book = [BOOK2[1]]; srv.etag = '"v3"';
  srv.streams[0].emit("contacts.changed", { reason: "forgotten", device_id: "d1" });
  await until(() => wiped && local.contacts_cache && local.contacts_cache.iv !== before, "wiped, then re-read");
  assert.strictEqual(contactCalls(srv).slice(-1)[0].inm, null, "after the wipe the book is read unconditionally");
  p.fire("pagehide");
});

test("popup: a 403 on the stream = live updates unavailable, the rest works; signing out elsewhere stops it all", async () => {
  const { idb, local, srv } = await signedInProfile();
  srv.eventsStatus = 403;
  const p = await openPopup(local, idb, srv);
  await until(() => p.$("refresh-contacts").dataset.live === "off", "live off");
  assert.strictEqual(local.token, "smsgw_p", "the token stays");
  assert.strictEqual(srv.calls.filter((c) => c.path === "/api/v1/events").length, 1, "no retry loop");
  await p.$("refresh-contacts").onclick();
  await until(() => p.$("status").textContent, "status");
  assert.match(p.$("status").textContent, /Contacts (updated|are up to date)/);
  // sign out in the options page: storage changes under the popup
  await p.C.signOut();
  p.changed.forEach((f) => f({ token: { oldValue: "smsgw_p" } }, "local"));
  assert.ok(!("contacts_cache" in local));
  assert.strictEqual(await p.KS.cacheKey(false), null);
});
