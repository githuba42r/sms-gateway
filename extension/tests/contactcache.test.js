"use strict";
// The encrypted contact cache (spec 2026-12-26 section 8.3/8.4): AES-256-GCM at rest with a non-extractable key, AAD = server +
// token id, minimal payload, staleness, 304 handling, refresh states, and the wipes (sign out, token drop, sign-in).
const test = require("node:test");
const assert = require("node:assert");
const { fakeIndexedDB, fakeStorage, scriptFetch } = require("./fakes.js");

const local = {}, session = {};
globalThis.self = { chrome: { storage: fakeStorage(local, session) } };
const CCmod = require("../src/contactcache.js");
const KSmod = require("../src/keystore.js");

const S = "https://sms.example.com";
const CFG = { server: S, token: "smsgw_x", token_id: "tok1", bound: true, thumbprint: "th1" };
const reset = (v) => { for (const k of Object.keys(local)) { delete local[k]; } Object.assign(local, v || {}); };

// A recording crypto.subtle (real WebCrypto underneath): every encrypt/decrypt with its IV and AAD.
function spySubtle() {
  const real = globalThis.crypto.subtle, calls = [];
  return {
    calls,
    generateKey: (...a) => { calls.push({ op: "generateKey", args: a }); return real.generateKey(...a); },
    encrypt: (alg, k, d) => { calls.push({ op: "encrypt", iv: alg.iv, aad: new TextDecoder().decode(alg.additionalData) }); return real.encrypt(alg, k, d); },
    decrypt: (alg, k, d) => { calls.push({ op: "decrypt", aad: new TextDecoder().decode(alg.additionalData) }); return real.decrypt(alg, k, d); },
    digest: (...a) => real.digest(...a), exportKey: (...a) => real.exportKey(...a), sign: (...a) => real.sign(...a)
  };
}
function setup(opts) {
  opts = opts || {};
  reset(opts.local || {});
  const subtle = spySubtle(), ks = KSmod.make({ indexedDB: fakeIndexedDB(), subtle });
  let t = opts.now || 1_000_000_000_000;
  const cc = CCmod.make({ storage: () => self.chrome.storage.local, keystore: () => ks, subtle: () => subtle, now: () => t, loadCfg: opts.loadCfg });
  return { cc, ks, subtle, tick: (ms) => { t += ms; }, now: () => t };
}

const BOOK = [
  { id: "c-9f1", name: "Alice Zebra", numbers: [{ number: "+61400111222", label: "mobile", valid: true }], source: "phone", device_id: "dev-77",
    notes: "secret note", sync_state: "on_phone", edited: false },
  { id: "c-2", name: "Bob Quokka", numbers: [{ number: "+61400333444", label: "work" }, { number: "+61400555666", label: "home" }], source: "web", device_id: null },
  { id: "c-3", name: "", numbers: [{ number: "+61400999999" }] },
  { id: "c-4", name: "No Number", numbers: [] }
];
const SYNCED = { "dev-77": { last_complete_ts: 1766700000, count: 2 } };
// pageFn over a scripted server: pages[i] = {etag, contacts, next}; answers 304 when If-None-Match matches.
function server(pages, synced) {
  const calls = [];
  const fn = async (cursor, etag) => {
    calls.push({ cursor, etag });
    const i = cursor ? Number(cursor.slice(1)) : 0, p = pages[i];
    if (p.fail) { throw p.fail; }
    if (etag && etag === p.etag) { return { status: 304, etag: p.etag, data: null }; }
    return { status: 200, etag: p.etag, data: { contacts: p.contacts, synced: synced === undefined ? SYNCED : synced, next_cursor: p.next || null } };
  };
  fn.calls = calls;
  return fn;
}
const b64dec = (s) => Buffer.from(s, "base64");

test("round trip: a 200 is stored encrypted and reads back as the minimal list only", async () => {
  const { cc } = setup();
  const r = await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  assert.strictEqual(r.state, "updated");
  const want = [{ name: "Alice Zebra", numbers: [{ number: "+61400111222" }] },
    { name: "Bob Quokka", numbers: [{ number: "+61400333444" }, { number: "+61400555666" }] }];
  assert.deepStrictEqual(r.entry.contacts, want);
  assert.strictEqual(r.entry.count, 2);
  const e = await cc.read(CFG);
  assert.deepStrictEqual(e.contacts, want, "no ids, notes, device ids, labels or sources survive");
  assert.strictEqual(e.etag, '"e1"');
  assert.deepStrictEqual(Object.keys(local.contacts_cache).sort(), ["ct", "etag", "fetched", "iv", "v"], "plaintext: version, ETag, fetch time (+ IV, ciphertext)");
  assert.strictEqual(local.contacts_cache.v, 1);
});

test("the persisted bytes contain no plaintext name, number or id; the IV is 96 bits and fresh per write; AAD = server + token id", async () => {
  const { cc, subtle } = setup();
  await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  const first = local.contacts_cache;
  const dump = JSON.stringify(local) + JSON.stringify(session) + b64dec(first.ct).toString("latin1") + b64dec(first.ct).toString("utf8");
  for (const s of ["Alice", "Zebra", "Bob", "Quokka", "61400111222", "400333444", "0111222", "c-9f1", "dev-77", "secret", "mobile"]) {
    assert.ok(!dump.includes(s), "plaintext leaked: " + s);
  }
  await cc.refresh(CFG, server([{ etag: '"e2"', contacts: BOOK.slice(1) }]));
  const enc = subtle.calls.filter((c) => c.op === "encrypt");
  assert.strictEqual(enc.length, 2);
  for (const c of enc) { assert.strictEqual(c.iv.length, 12); assert.strictEqual(c.aad, S + "\ntok1"); }
  assert.notStrictEqual(Buffer.from(enc[0].iv).toString("hex"), Buffer.from(enc[1].iv).toString("hex"));
  assert.notStrictEqual(first.iv, local.contacts_cache.iv);
  const gen = subtle.calls.filter((c) => c.op === "generateKey");
  assert.strictEqual(gen.length, 1, "one key, reused");
  assert.deepStrictEqual(gen[0].args, [{ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]]);
});

test("AAD mismatch (another token id or server) does not decrypt: treated as empty", async () => {
  const { cc } = setup();
  await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  assert.ok(await cc.read(CFG));
  assert.strictEqual(await cc.read(Object.assign({}, CFG, { token_id: "tok2" })), null);
  assert.strictEqual(await cc.read(Object.assign({}, CFG, { server: "https://other.example.com" })), null);
});

test("corrupt, tampered, foreign-version or keyless caches read as empty and never throw", async () => {
  const { cc, ks } = setup();
  await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  const good = Object.assign({}, local.contacts_cache);
  const bad = [
    null, "junk", 42, {}, Object.assign({}, good, { v: 2 }), Object.assign({}, good, { iv: "AAAA" }), Object.assign({}, good, { ct: "!!!" }),
    Object.assign({}, good, { ct: Buffer.from(b64dec(good.ct).map((b, i) => (i === 3 ? b ^ 1 : b))).toString("base64") }),
    Object.assign({}, good, { etag: '"forged"' }), Object.assign({}, good, { fetched: "soon" })
  ];
  for (const rec of bad) { local.contacts_cache = rec; assert.strictEqual(await cc.read(CFG), null, JSON.stringify(rec)); }
  local.contacts_cache = good;
  assert.ok(await cc.read(CFG));
  await ks.removeCacheKey();
  assert.strictEqual(await cc.read(CFG), null, "the key is gone: the blob is useless");
  assert.strictEqual(await cc.read(null), null);
});

test("an unreadable cache never sends its ETag (a 304 would leave nothing to show)", async () => {
  const { cc, ks } = setup();
  await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  await ks.removeCacheKey();
  const srv = server([{ etag: '"e1"', contacts: BOOK }]);
  const r = await cc.refresh(CFG, srv);
  assert.deepStrictEqual(srv.calls, [{ cursor: "", etag: null }]);
  assert.strictEqual(r.state, "updated"); assert.strictEqual(r.entry.count, 2);
});

test("staleness: fresh for less than 10 minutes after the fetch, stale at 10 minutes or with no cache", () => {
  const t = 5_000_000;
  assert.strictEqual(CCmod.STALE_MS, 600000);
  assert.strictEqual(CCmod.isStale(null, t), true);
  assert.strictEqual(CCmod.isStale({ fetched: t }, t), false);
  assert.strictEqual(CCmod.isStale({ fetched: t - 599999 }, t), false);
  assert.strictEqual(CCmod.isStale({ fetched: t - 600000 }, t), true);
  assert.strictEqual(CCmod.isStale({ fetched: t + 60000 }, t), false, "a clock step back does not loop");
  assert.strictEqual(CCmod.isStale({}, t), true);
});

test("304: If-None-Match with the stored ETag, only the fetch time moves (same ciphertext), no redraw", async () => {
  const h = setup();
  const srv = server([{ etag: '"e1"', contacts: BOOK }]);
  await h.cc.refresh(CFG, srv);
  const before = Object.assign({}, local.contacts_cache), seen = [];
  h.cc.onChange((e) => seen.push(e));
  h.tick(11 * 60 * 1000);
  const r = await h.cc.refresh(CFG, srv);
  assert.deepStrictEqual(srv.calls[1], { cursor: "", etag: '"e1"' });
  assert.strictEqual(r.state, "same");
  assert.strictEqual(r.entry.count, 2);
  assert.strictEqual(local.contacts_cache.fetched, h.now());
  assert.ok(local.contacts_cache.fetched > before.fetched);
  assert.strictEqual(local.contacts_cache.ct, before.ct); assert.strictEqual(local.contacts_cache.iv, before.iv);
  assert.strictEqual(seen.length, 0, "nothing changed: no redraw");
  assert.strictEqual(CCmod.isStale(await h.cc.read(CFG), h.now()), false);
});

test("several pages: a 304 page keeps its contacts, a changed later page is replaced; a 200 page refetches the rest", async () => {
  const { cc } = setup();
  const pages = [{ etag: '"p0"', contacts: [BOOK[0]], next: "p1" }, { etag: '"p1"', contacts: [BOOK[1]], next: null }];
  await cc.refresh(CFG, server(pages));
  pages[1] = { etag: '"p1b"', contacts: [{ name: "Carol", numbers: [{ number: "+61400777888" }] }], next: null };
  const srv = server(pages), r = await cc.refresh(CFG, srv);
  assert.deepStrictEqual(srv.calls, [{ cursor: "", etag: '"p0"' }, { cursor: "p1", etag: '"p1"' }]);
  assert.strictEqual(r.state, "updated");
  assert.deepStrictEqual(r.entry.contacts.map((c) => c.name), ["Alice Zebra", "Carol"]);
  pages[0] = { etag: '"p0b"', contacts: [BOOK[1]], next: "p1" };
  const srv2 = server(pages), r2 = await cc.refresh(CFG, srv2);
  assert.deepStrictEqual(srv2.calls, [{ cursor: "", etag: '"p0"' }, { cursor: "p1", etag: null }], "after a changed page nothing is conditional");
  assert.deepStrictEqual(r2.entry.contacts.map((c) => c.name), ["Bob Quokka", "Carol"]);
});

test("no sync yet: an empty book with no completed phone sync says so; web-only contacts still count", async () => {
  const { cc } = setup();
  const r = await cc.refresh(CFG, server([{ etag: '"e0"', contacts: [] }], {}));
  assert.strictEqual(r.entry.empty, true);
  assert.strictEqual(CCmod.message(r).text, "No contacts synced yet from your phone");
  const r304 = await cc.refresh(CFG, server([{ etag: '"e0"', contacts: [] }], {}));
  assert.strictEqual(r304.state, "same");
  assert.strictEqual(CCmod.message(r304).text, "No contacts synced yet from your phone", "kept across a 304");
  const r2 = await cc.refresh(CFG, server([{ etag: '"e1"', contacts: [BOOK[1]] }], { d: { last_complete_ts: null, count: 0 } }));
  assert.strictEqual(r2.entry.empty, false); assert.strictEqual(r2.entry.count, 1);
  const r3 = await cc.refresh(CFG, server([{ etag: '"e2"', contacts: [] }], SYNCED));
  assert.strictEqual(r3.entry.empty, false, "a phone synced an empty book");
  assert.strictEqual(CCmod.message(r3, () => "10:00").text, "Contacts updated 10:00 (0)");
});

test("a refresh asked for while one runs joins it and runs one more pass (an event mid-fetch is not lost)", async () => {
  const { cc } = setup();
  let release, etag = '"e1"';
  const gate = new Promise((ok) => { release = ok; });
  const calls = [];
  const fn = async (cursor, inm) => {
    calls.push(inm);
    if (calls.length === 1) { await gate; }
    return inm === etag ? { status: 304, etag, data: null } : { status: 200, etag, data: { contacts: BOOK, synced: SYNCED, next_cursor: null } };
  };
  const a = cc.refresh(CFG, fn), b = cc.refresh(CFG, fn), c = cc.refresh(CFG, fn);
  assert.strictEqual(a, b); assert.strictEqual(b, c);
  release();
  const r = await a;
  assert.deepStrictEqual(calls, [null, '"e1"'], "exactly one follow-up pass, conditional");
  assert.strictEqual(r.state, "updated", "a pass in the run changed the cache");
});

test("errors leave the cache as it was and report a short message", async () => {
  const { cc } = setup();
  await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  const before = JSON.stringify(local);
  const r = await cc.refresh(CFG, server([{ fail: { kind: "network", message: "x" } }]));
  assert.strictEqual(r.state, "error");
  assert.strictEqual(r.entry.count, 2, "what was cached is still shown");
  assert.strictEqual(JSON.stringify(local), before);
  assert.strictEqual(CCmod.message(r).text, "Could not refresh contacts: the server cannot be reached.");
  assert.strictEqual(CCmod.message({ state: "error", error: { kind: "api", message: "The server refused the request (500)." } }).text, "Could not refresh contacts.");
  const odd = await setup().cc.refresh(CFG, async () => ({ status: 304, etag: '"zz"' }));
  assert.strictEqual(odd.state, "error", "a 304 for a page we hold nothing for is not trusted");
});

test("a wipe (forgotten, sign out) while a refresh runs: the late answer is dropped, nothing is stored", async () => {
  const { cc, ks } = setup();
  let release;
  const gate = new Promise((ok) => { release = ok; });
  const p = cc.refresh(CFG, async () => { await gate; return { status: 200, etag: '"e1"', data: { contacts: BOOK, synced: SYNCED } }; });
  await new Promise((ok) => setTimeout(ok, 5));
  await cc.wipe();
  release();
  assert.strictEqual((await p).state, "discarded");
  assert.ok(!("contacts_cache" in local));
  assert.strictEqual(await ks.cacheKey(false), null);
});

test("signed out (or in again) in another page meanwhile: the answer is not written", async () => {
  let cur = CFG;
  const { cc } = setup({ loadCfg: async () => cur });
  assert.strictEqual((await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]))).state, "updated");
  cur = { server: S };
  delete local.contacts_cache;
  assert.strictEqual((await cc.refresh(CFG, server([{ etag: '"e2"', contacts: BOOK }]))).state, "discarded");
  assert.ok(!("contacts_cache" in local));
  cur = Object.assign({}, CFG, { token_id: "tok9" });
  assert.strictEqual((await cc.refresh(CFG, server([{ etag: '"e2"', contacts: BOOK }]))).state, "discarded");
});

test("wipe removes the data and the key, tells the listeners, and never throws", async () => {
  const { cc, ks } = setup();
  await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
  const seen = [];
  cc.onChange((e) => seen.push(e));
  await cc.wipe();
  assert.ok(!("contacts_cache" in local));
  assert.strictEqual(await ks.cacheKey(false), null);
  assert.deepStrictEqual(seen, [null]);
  const broken = CCmod.make({ storage: () => { throw new Error("no storage"); }, keystore: () => ({ removeCacheKey: () => Promise.reject(new Error("x")) }) });
  await broken.wipe();
});

test("Refresh contacts button: busy + disabled while running, a second press is ignored, then the status line", async () => {
  const attrs = {}, btn = { disabled: false, setAttribute: (k, v) => { attrs[k] = v; }, removeAttribute: (k) => { delete attrs[k]; } };
  const said = [];
  let release, runs = 0;
  const run = () => { runs++; return new Promise((ok) => { release = ok; }); };
  const p = CCmod.pressRefresh(btn, run, (t, ok) => said.push([t, ok]), () => "9:41");
  assert.strictEqual(btn.disabled, true); assert.strictEqual(attrs["aria-busy"], "true");
  assert.strictEqual(await CCmod.pressRefresh(btn, run, () => {}), undefined);
  assert.strictEqual(runs, 1, "no second fetch while busy");
  release({ state: "updated", entry: { fetched: 1, count: 42, empty: false } });
  await p;
  assert.strictEqual(btn.disabled, false); assert.ok(!("aria-busy" in attrs));
  assert.deepStrictEqual(said, [["Contacts updated 9:41 (42)", true]]);
  const say2 = [];
  await CCmod.pressRefresh(btn, async () => ({ state: "same", entry: { fetched: 1, count: 42 } }), (t, ok) => say2.push([t, ok]));
  await CCmod.pressRefresh(btn, async () => { throw { kind: "network" }; }, (t, ok) => say2.push([t, ok]));
  await CCmod.pressRefresh(btn, async () => ({ state: "same", entry: { fetched: 1, count: 0, empty: true } }), (t, ok) => say2.push([t, ok]));
  assert.deepStrictEqual(say2, [["Contacts are up to date", true], ["Could not refresh contacts: the server cannot be reached.", false],
    ["No contacts synced yet from your phone", true]]);
  assert.strictEqual(btn.disabled, false);
});

// ---- the client wipes the cache with the token ----
const C = require("../src/client.js");
async function signedInWithCache() {
  const KS = KSmod.make({ indexedDB: fakeIndexedDB() });
  C.useKeystore(KS);
  const k = await KS.newKey();
  reset({ server: S, token: "smsgw_b", token_id: "t1", bound: true, thumbprint: k.thumbprint });
  const cfg = await C.load();
  const r = await C.cache.refresh(cfg, server([{ etag: '"e1"', contacts: BOOK }]));
  assert.strictEqual(r.state, "updated");
  assert.ok(local.contacts_cache && await KS.cacheKey(false));
  return KS;
}

test("sign out wipes the cache data and its key (online or not)", async () => {
  let KS = await signedInWithCache();
  scriptFetch([[200, { ok: true }]]);
  await C.signOut();
  assert.deepStrictEqual(local, { server: S });
  assert.strictEqual(await KS.cacheKey(false), null);
  KS = await signedInWithCache();
  scriptFetch(["network"]);
  await C.signOut();
  assert.deepStrictEqual(local, { server: S });
  assert.strictEqual(await KS.cacheKey(false), null);
});

test("a plain 401 (forget) and a key-mismatch drop wipe the cache", async () => {
  let KS = await signedInWithCache();
  await C.forget();
  assert.deepStrictEqual(local, { server: S }); assert.strictEqual(await KS.cacheKey(false), null);
  KS = await signedInWithCache();
  scriptFetch([[401, { error: "key_proof_invalid" }]]);
  await assert.rejects(C.conversations(), (e) => e.kind === "rebind");
  assert.deepStrictEqual(local, { server: S }); assert.strictEqual(await KS.cacheKey(false), null);
  KS = await signedInWithCache();
  scriptFetch([[401, { error: "key_proof_required" }]]);
  const r = await C.cache.refresh(await C.load(), C.contactsPage);
  assert.strictEqual(r.state, "error"); assert.strictEqual(r.error.kind, "rebind");
  assert.deepStrictEqual(local, { server: S }, "a refresh that hits a key mismatch also drops token and cache");
});

test("a new sign-in (same or another server) wipes the old cache before storing the token", async () => {
  const KS = await signedInWithCache();
  const R = "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/";
  self.chrome.identity = { getRedirectURL: () => R, launchWebAuthFlow: async (d) => { const st = new URL(d.url).searchParams.get("state"); return R + "?code=c1&state=" + st; } };
  globalThis.fetch = async (url, init) => {
    if (url.endsWith("/oauth/token")) {
      const pk = JSON.parse(init.body).public_key, th = await KS.thumbprintOf(Buffer.from(pk.replace(/-/g, "+").replace(/_/g, "/"), "base64"));
      return { ok: true, status: 200, json: async () => ({ access_token: "smsgw_new", token_type: "key-bound", key_thumbprint: th, token_id: "t2" }) };
    }
    return { ok: true, status: 200, json: async () => ({ ok: true }) };
  };
  await C.oauthSignIn("https://other.example.com", { label: "x" });
  assert.ok(!("contacts_cache" in local));
  assert.strictEqual(local.server, "https://other.example.com");
  assert.strictEqual(await KS.cacheKey(false), null);
});

test("no contact data in storage.sync, localStorage or the console", async () => {
  const logs = [];
  const orig = {};
  for (const m of ["log", "info", "warn", "error", "debug"]) { orig[m] = console[m]; console[m] = (...a) => logs.push(a.join(" ")); }
  try {
    const { cc } = setup();
    await cc.refresh(CFG, server([{ etag: '"e1"', contacts: BOOK }]));
    await cc.refresh(CFG, server([{ fail: { kind: "api", status: 500, message: "boom" } }]));
    await cc.read(Object.assign({}, CFG, { token_id: "zz" }));
  } finally { Object.assign(console, orig); }
  assert.deepStrictEqual(logs, []);
  const fs = require("node:fs"), path = require("node:path");
  for (const f of ["contactcache.js", "live.js", "popup.js", "client.js"]) {
    const t = fs.readFileSync(path.join(__dirname, "..", "src", f), "utf8");
    assert.ok(!/storage\.sync|localStorage|sessionStorage|console\./.test(t), f);
  }
});
