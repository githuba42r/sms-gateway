// The contact cache (docs/superpowers/specs/2026-12-26-extension-oauth-design.md section 8.3). Names for the messages list, the
// thread title and the Send typeahead come from here, not from a download on every popup open.
//
// At rest it is ONLY ciphertext: storage.local "contacts_cache" = {v, etag, fetched, iv, ct}. ct is AES-256-GCM under the
// non-extractable key "aes:contacts" in the extension's IndexedDB (keystore.js), a fresh 96-bit IV for every write, and
// AAD = "<server origin>\n<token id>" so the blob only opens for this browser profile and this registration. The plaintext fields
// are the version, the first page's ETag and the fetch time; the encrypted payload holds the minimal list
// [{name, numbers:[{number}]}] (no ids, notes, device ids or labels) plus the page cursors/ETags needed for If-None-Match.
// A corrupt, mismatched or undecryptable cache reads as empty: nothing here throws to the UI. Contact data is never logged.
(function (root) {
  "use strict";
  var KEY = "contacts_cache", VERSION = 1, STALE_MS = 10 * 60 * 1000, MAX_PAGES = 20;

  function b64(bytes) { var s = ""; for (var i = 0; i < bytes.length; i++) { s += String.fromCharCode(bytes[i]); } return btoa(s); }
  function unb64(s) { var t = atob(s), out = new Uint8Array(t.length); for (var i = 0; i < t.length; i++) { out[i] = t.charCodeAt(i); } return out; }
  function utf8(s) { return new TextEncoder().encode(s); }

  // The server's contact rows -> [{name, numbers:[{number}]}]: named contacts with at least one number, nothing else kept.
  function minimal(contacts) {
    var out = [];
    (contacts || []).forEach(function (c) {
      if (!c || typeof c.name !== "string" || !c.name) { return; }
      var nums = (c.numbers || []).filter(function (n) { return n && typeof n.number === "string" && n.number; })
        .map(function (n) { return { number: n.number }; });
      if (nums.length) { out.push({ name: c.name, numbers: nums }); }
    });
    return out;
  }
  // Has any phone completed a contacts sync? (`synced` of GET /api/v1/contacts: {device_id: {last_complete_ts, count}})
  function anySync(synced) {
    return Object.keys(synced || {}).some(function (k) { return synced[k] && synced[k].last_complete_ts; });
  }
  function aadFor(cfg) { return utf8(String(cfg.server || "") + "\n" + String(cfg.token_id || cfg.thumbprint || "")); }
  function isStale(entry, now) { return !entry || !(now - entry.fetched < STALE_MS); }

  // deps: {storage: () => storage.local area, keystore: () => keystore, subtle: () => SubtleCrypto, now: () => ms,
  //        loadCfg: () => Promise<cfg>}. Each is resolved when first needed.
  function make(deps) {
    deps = deps || {};
    var KS = deps.keystore || function () { return root.SGKeystore || require("./keystore.js"); };
    var subtle = deps.subtle || function () { return (root.crypto || globalThis.crypto).subtle; };
    var now = deps.now || Date.now;
    var storage = deps.storage || function () { return (root.browser || root.chrome).storage.local; };
    var gen = 0, running = null, again = false, listeners = [];

    function sget() { return new Promise(function (ok) { storage().get([KEY], function (v) { ok((v || {})[KEY]); }); }); }
    function sset(rec) { return new Promise(function (ok) { var v = {}; v[KEY] = rec; storage().set(v, function () { ok(); }); }); }
    function sdel() { return new Promise(function (ok) { storage().remove(KEY, function () { ok(); }); }); }
    function emit(entry) { listeners.slice().forEach(function (fn) { try { fn(entry); } catch (e) { /* a listener's problem */ } }); }

    // -> {contacts, count, empty, fetched, etag, pages, rec} or null (no cache / not for this cfg / damaged). Never rejects.
    async function read(cfg) {
      try {
        if (!cfg || !cfg.server) { return null; }
        var rec = await sget();
        if (!rec || rec.v !== VERSION || typeof rec.iv !== "string" || typeof rec.ct !== "string" || typeof rec.fetched !== "number") { return null; }
        var key = await KS().cacheKey(false);
        if (!key) { return null; }
        var iv = unb64(rec.iv);
        if (iv.length !== 12) { return null; }
        var pt = await subtle().decrypt({ name: "AES-GCM", iv: iv, additionalData: aadFor(cfg) }, key, unb64(rec.ct));
        var p = JSON.parse(new TextDecoder().decode(pt));
        if (!p || !Array.isArray(p.p) || !p.p.length || p.p[0].e !== rec.etag) { return null; }
        return entryOf(p, rec);
      } catch (e) { return null; }
    }
    function entryOf(p, rec) {
      var contacts = [];
      p.p.forEach(function (pg) { contacts = contacts.concat(minimal(pg.l)); });
      return { contacts: contacts, count: contacts.length, empty: !contacts.length && !p.s, fetched: rec.fetched, etag: rec.etag, pages: p.p, synced: !!p.s, rec: rec };
    }

    async function write(cfg, payload) {
      var key = await KS().cacheKey(true), iv = new Uint8Array(12);
      (root.crypto || globalThis.crypto).getRandomValues(iv);   // a fresh 96-bit IV for every write
      var ct = new Uint8Array(await subtle().encrypt({ name: "AES-GCM", iv: iv, additionalData: aadFor(cfg) }, key, utf8(JSON.stringify(payload))));
      var rec = { v: VERSION, etag: payload.p[0].e, fetched: now(), iv: b64(iv), ct: b64(ct) };
      await sset(rec);
      return rec;
    }

    // Is cfg still the signed-in config (another page may have signed out or in meanwhile)? Then a write may go ahead.
    async function stillCurrent(cfg) {
      if (!deps.loadCfg) { return true; }
      try { var c = await deps.loadCfg(); return !!(c && c.token && c.server === cfg.server && c.token_id === cfg.token_id && c.thumbprint === cfg.thumbprint); }
      catch (e) { return false; }
    }

    // One conditional pass over the pages. pageFn(cursor, etag|null) -> {status: 200|304, etag, data}. A 304 page keeps its
    // cached contacts and next cursor; from the first 200 page on, the rest is fetched unconditionally.
    async function once(cfg, pageFn) {
      var g = gen, old = await read(cfg), oldPages = old ? old.pages : [], pages = [], changed = false, cursor = "";
      try {
        for (var i = 0; i < MAX_PAGES; i++) {
          var o = !changed && oldPages[i] && oldPages[i].c === cursor ? oldPages[i] : null;
          var r = await pageFn(cursor, o ? o.e : null), pg;
          if (r && r.status === 304 && o) { pg = o; }
          else if (r && r.status === 200 && r.data) {
            changed = true;
            pg = { c: cursor, e: r.etag || "", n: r.data.next_cursor || "", l: minimal(r.data.contacts) };
            if (i === 0) { pg.s = anySync(r.data.synced); }
          } else { throw { kind: "api", code: "bad_answer", message: "The server's answer was not usable." }; }
          pages.push(pg);
          if (!pg.n) { break; }
          cursor = pg.n;
        }
      } catch (e) { return { state: "error", error: e, entry: old }; }
      if (pages.length !== oldPages.length) { changed = true; }
      // wiped (forgotten, sign out) or signed in/out elsewhere while this ran: keep nothing from this pass
      if (g !== gen || !(await stillCurrent(cfg))) { return { state: "discarded", entry: null }; }
      var payload = { p: pages, s: !!(pages[0] && pages[0].s) }, rec;
      try {
        if (changed) { rec = await write(cfg, payload); }
        else { rec = Object.assign({}, old.rec, { fetched: now() }); await sset(rec); }   // 304: only the fetch time moves
      } catch (e) { return { state: "error", error: { kind: "keystore", message: "This browser could not store the contacts." }, entry: old }; }
      var entry = entryOf(payload, rec);
      if (changed) { emit(entry); }
      return { state: changed ? "updated" : "same", entry: entry };
    }

    // Conditional refresh. A call while one runs joins it and asks for one more pass afterwards (an event that arrives mid-fetch is
    // never lost). The result: {state: "updated"|"same"|"error"|"discarded", entry, error?}; "updated" if any pass changed it.
    function refresh(cfg, pageFn) {
      if (running) { again = true; return running; }
      running = (async function () {
        var r, any = false;
        do { again = false; r = await once(cfg, pageFn); if (r.state === "updated") { any = true; } } while (again);
        if (any && r.state === "same") { r = { state: "updated", entry: r.entry }; }
        return r;
      })();
      running.then(function () { running = null; }, function () { running = null; });
      return running;
    }

    // Data and key gone (sign out, token drop, forgotten, a new sign-in). Never rejects.
    async function wipe() {
      gen++;
      try { await sdel(); } catch (e) { /* nothing stored */ }
      try { await KS().removeCacheKey(); } catch (e) { /* no key storage */ }
      emit(null);
    }

    return {
      read: read, refresh: refresh, wipe: wipe, isStale: isStale, minimal: minimal,
      onChange: function (fn) { listeners.push(fn); },
      useKeystore: function (ks) { KS = function () { return ks; }; },
      useLoadCfg: function (fn) { deps.loadCfg = fn; }
    };
  }

  // The status line after a Refresh contacts press. fmt(ms) -> a short time.
  function message(r, fmt) {
    if (!r || r.state === "error" || r.state === "discarded") {
      var e = r && r.error;
      if (e && e.kind === "network") { return { text: "Could not refresh contacts: the server cannot be reached.", ok: false }; }
      if (e && e.kind === "clock") { return { text: e.message, ok: false }; }
      return { text: "Could not refresh contacts.", ok: false };
    }
    if (r.entry && r.entry.empty) { return { text: "No contacts synced yet from your phone", ok: true }; }
    if (r.state === "same") { return { text: "Contacts are up to date", ok: true }; }
    return { text: "Contacts updated " + fmt(r.entry.fetched) + " (" + r.entry.count + ")", ok: true };
  }

  // The Refresh contacts button: busy (aria-busy, disabled) while running, a press while busy does nothing, then the status line.
  // btn: {disabled, setAttribute, removeAttribute}; run() -> refresh result; say(text, ok).
  async function pressRefresh(btn, run, say, fmt) {
    if (btn.disabled) { return undefined; }
    btn.disabled = true; btn.setAttribute("aria-busy", "true");
    var r;
    try { r = await run(); } catch (e) { r = { state: "error", error: e }; }
    finally { btn.disabled = false; btn.removeAttribute("aria-busy"); }
    var m = message(r, fmt || function (ms) { return new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); });
    say(m.text, m.ok);
    return r;
  }

  var cc = make();
  cc.make = make; cc.message = message; cc.pressRefresh = pressRefresh; cc.KEY = KEY; cc.STALE_MS = STALE_MS; cc.VERSION = VERSION;
  if (typeof module !== "undefined" && module.exports) { module.exports = cc; } else { root.SGContactCache = cc; }
})(typeof self !== "undefined" ? self : this);
