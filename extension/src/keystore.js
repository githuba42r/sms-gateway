// The browser-bound key (docs/superpowers/specs/2026-12-26-extension-oauth-design.md sections 1.2, 2, 4): ECDSA P-256 pairs made
// by WebCrypto with a NON-extractable private key, kept as CryptoKey objects in this extension's IndexedDB
// (database "smsgw-extension", store "keys", keyed by thumbprint). The private key cannot be read out, even by the extension.
// A new pair is made for every registration; storage.local only remembers the thumbprint of the key the token is bound to.
// The same store also keeps one non-extractable AES-256-GCM key (id "aes:contacts", spec section 8.3) that encrypts the contact
// cache in storage.local (contactcache.js). prune() never touches "aes:" ids; removeCacheKey() deletes it (sign out, token drop).
(function (root) {
  "use strict";
  var DB = "smsgw-extension", STORE = "keys", AES_ID = "aes:contacts", AES = { name: "AES-GCM", length: 256 }, ALG = { name: "ECDSA", namedCurve: "P-256" }, SIG = { name: "ECDSA", hash: "SHA-256" };

  function b64url(bytes) {
    var s = "";
    for (var i = 0; i < bytes.length; i++) { s += String.fromCharCode(bytes[i]); }
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  // deps: {subtle, indexedDB}; each is read when first needed, so loading this file never touches either.
  function make(deps) {
    deps = deps || {};
    var dbp = null;
    function subtle() { return deps.subtle || (root.crypto || globalThis.crypto).subtle; }
    function factory() {
      var f = deps.indexedDB || root.indexedDB || globalThis.indexedDB;
      if (!f) { throw { code: "no_keystore", message: "This browser cannot keep a key for the extension." }; }
      return f;
    }
    function open() {
      if (!dbp) {
        dbp = new Promise(function (ok, no) {
          var r = factory().open(DB, 1);
          r.onupgradeneeded = function () { if (!r.result.objectStoreNames.contains(STORE)) { r.result.createObjectStore(STORE); } };
          r.onsuccess = function () { ok(r.result); };
          r.onerror = function () { dbp = null; no(r.error || { code: "no_keystore" }); };
          r.onblocked = function () { dbp = null; no({ code: "no_keystore" }); };
        });
      }
      return dbp;
    }
    function tx(mode, fn) {
      return open().then(function (db) {
        return new Promise(function (ok, no) {
          var t = db.transaction(STORE, mode), req = fn(t.objectStore(STORE)), out;
          if (req) { req.onsuccess = function () { out = req.result; }; }
          t.oncomplete = function () { ok(out); };
          t.onerror = t.onabort = function () { no(t.error || { code: "no_keystore" }); };
        });
      });
    }

    async function thumbprintOf(publicRawBytes) { return b64url(new Uint8Array(await subtle().digest("SHA-256", publicRawBytes))); }

    // A fresh pair, stored. -> {privateKey, publicKey, publicRaw (b64url 65-byte point), thumbprint}
    async function newKey() {
      var pair = await subtle().generateKey(ALG, false, ["sign", "verify"]);   // extractable:false; the public half stays exportable
      var raw = new Uint8Array(await subtle().exportKey("raw", pair.publicKey));
      var rec = { privateKey: pair.privateKey, publicKey: pair.publicKey, publicRaw: b64url(raw), thumbprint: await thumbprintOf(raw), created: Date.now() };
      await tx("readwrite", function (s) { return s.put(rec, rec.thumbprint); });
      return rec;
    }
    function get(thumbprint) {
      if (!thumbprint) { return Promise.resolve(null); }
      return tx("readonly", function (s) { return s.get(thumbprint); }).then(function (r) { return r || null; });
    }
    // The stored key for `thumbprint`, else a new one (the spec's getOrCreateKey; registrations always call newKey()).
    async function getOrCreateKey(thumbprint) { return (await get(thumbprint)) || newKey(); }

    async function sign(rec, bytes) {
      return b64url(new Uint8Array(await subtle().sign(SIG, rec.privateKey, bytes)));   // WebCrypto gives raw r||s (64 bytes)
    }
    // A sign(bytes) function for the stored key; rejects with {code:"key_missing"} when the key is gone.
    function signer(thumbprint) {
      return async function (bytes) {
        var rec = await get(thumbprint);
        if (!rec) { throw { code: "key_missing" }; }
        return sign(rec, bytes);
      };
    }
    function remove(thumbprint) {
      if (!thumbprint) { return Promise.resolve(); }
      return tx("readwrite", function (s) { return s.delete(thumbprint); });
    }
    // The contact-cache AES key (a CryptoKey, never exported). create:false gives null when there is none; create:true makes and
    // stores one first. Calls are serialised so two writers never make two keys (the second would orphan the first's ciphertext).
    var aesp = Promise.resolve();
    function cacheKey(create) {
      var p = aesp.then(async function () {
        var rec = await tx("readonly", function (s) { return s.get(AES_ID); });
        if (rec && rec.key) { return rec.key; }
        if (!create) { return null; }
        var key = await subtle().generateKey(AES, false, ["encrypt", "decrypt"]);   // extractable:false
        await tx("readwrite", function (s) { return s.put({ key: key, created: Date.now() }, AES_ID); });
        return key;
      });
      aesp = p.catch(function () {});
      return p;
    }
    function removeCacheKey() {
      var p = aesp.then(function () { return tx("readwrite", function (s) { return s.delete(AES_ID); }); });
      aesp = p.catch(function () {});
      return p;
    }

    // Delete every key except those listed (keys left behind by an abandoned sign-in). minAgeMs: only keys older than that, so a
    // sign-in still running in another tab keeps its key.
    async function prune(keep, minAgeMs) {
      keep = (keep || []).filter(Boolean);
      var all = (await tx("readonly", function (s) { return s.getAllKeys(); })) || [], cutoff = Date.now() - (minAgeMs || 0);
      for (var i = 0; i < all.length; i++) {
        if (keep.indexOf(all[i]) >= 0 || String(all[i]).indexOf("aes:") === 0) { continue; }   // the cache key is not a leftover
        var rec = minAgeMs ? await get(all[i]) : null;
        if (!minAgeMs || !rec || !(rec.created > cutoff)) { await remove(all[i]); }
      }
    }

    return { newKey: newKey, get: get, getOrCreateKey: getOrCreateKey, sign: sign, signer: signer, remove: remove, prune: prune, thumbprintOf: thumbprintOf,
             cacheKey: cacheKey, removeCacheKey: removeCacheKey };
  }

  var ks = make();
  ks.make = make; ks.DB = DB; ks.STORE = STORE; ks.AES_ID = AES_ID;
  if (typeof module !== "undefined" && module.exports) { module.exports = ks; } else { root.SGKeystore = ks; }
})(typeof self !== "undefined" ? self : this);
