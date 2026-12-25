"use strict";
// Test doubles shared by the OAuth / key tests (not a test file itself). Real WebCrypto (Node 20+ globalThis.crypto.subtle) is used.

// A minimal in-memory IndexedDB: open() with onupgradeneeded/onsuccess, one transaction per call, get/put/delete/getAllKeys,
// oncomplete after the request's onsuccess. Values are kept by reference (CryptoKey objects survive, as in a browser).
function fakeIndexedDB() {
  const dbs = new Map();
  const later = (fn) => setTimeout(fn, 0);
  return {
    dbs,
    open(name) {
      const req = {};
      later(() => {
        let db = dbs.get(name), fresh = false;
        if (!db) {
          fresh = true;
          const stores = new Map();
          db = {
            stores,
            objectStoreNames: { contains: (n) => stores.has(n) },
            createObjectStore: (n) => { stores.set(n, new Map()); },
            transaction(store, mode) {
              const m = stores.get(store), t = {};
              if (!m) { throw new Error("NotFoundError"); }
              t.objectStore = () => {
                const op = (fn) => {
                  const r = {};
                  later(() => {
                    if (mode !== "readwrite" && fn.write) { t.error = new Error("ReadOnlyError"); t.onerror && t.onerror(); return; }
                    r.result = fn(); r.onsuccess && r.onsuccess(); later(() => t.oncomplete && t.oncomplete());
                  });
                  return r;
                };
                const w = (f) => { f.write = true; return f; };
                return {
                  get: (k) => op(() => m.get(k)),
                  put: (v, k) => op(w(() => { m.set(k, v); return k; })),
                  delete: (k) => op(w(() => { m.delete(k); })),
                  getAllKeys: () => op(() => Array.from(m.keys()))
                };
              };
              return t;
            }
          };
          dbs.set(name, db);
        }
        req.result = db;
        if (fresh && req.onupgradeneeded) { req.onupgradeneeded(); }
        req.onsuccess && req.onsuccess();
      });
      return req;
    }
  };
}

// chrome.storage.local / session in memory.
function fakeStorage(local, session) {
  local = local || {}; session = session || {};
  const area = (o) => ({
    get: (k, cb) => { const keys = [].concat(k); const v = {}; keys.forEach((x) => { if (x in o) { v[x] = o[x]; } }); cb(v); },
    set: (v, cb) => { Object.assign(o, v); cb && cb(); },
    remove: (k, cb) => { [].concat(k).forEach((x) => delete o[x]); cb && cb(); }
  });
  return { local: area(local), session: area(session) };
}

// A fetch driven by a queue of [status, body, headers?] answers (the last one repeats); records every request.
function scriptFetch(answers) {
  const seen = [];
  globalThis.fetch = async (url, init) => {
    seen.push({ url, init });
    const a = answers.length > 1 ? answers.shift() : answers[0];
    if (a === "network") { throw new TypeError("network"); }
    const [status, body, headers] = a;
    return { ok: status >= 200 && status < 300, status, headers: { get: (h) => (headers || {})[h] || null }, body: streamFrom([]),
      json: async () => { if (body === undefined) { throw new Error("no body"); } return body; } };
  };
  return seen;
}

// A ReadableStream of the given chunks (strings are UTF-8 encoded). opts.hold: stay open after the last chunk until `signal`
// aborts (a live SSE connection); otherwise close.
function streamFrom(chunks, opts) {
  opts = opts || {};
  const te = new TextEncoder();
  return new ReadableStream({
    start(c) {
      for (const ch of chunks) { c.enqueue(typeof ch === "string" ? te.encode(ch) : ch); }
      if (!opts.hold) { c.close(); return; }
      if (opts.signal) { opts.signal.addEventListener("abort", () => { try { c.error(new DOMException("aborted", "AbortError")); } catch (e) { /* closed */ } }); }
    }
  });
}

function b64urlDecode(s) { return new Uint8Array(Buffer.from(String(s).replace(/-/g, "+").replace(/_/g, "/"), "base64")); }
const enc = (s) => new TextEncoder().encode(s);
const sha256hex = (s) => require("node:crypto").createHash("sha256").update(Buffer.from(typeof s === "string" ? enc(s) : s)).digest("hex");

// Verify a proof the way the server will (spec 3.4): ECDSA P-256 / SHA-256 over METHOD|path?query|sha256hex(body)|ts, raw r||s.
async function verifyProof(publicRawB64, method, pathWithQuery, body, headers) {
  const pub = await crypto.subtle.importKey("raw", b64urlDecode(publicRawB64), { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
  const ts = headers["X-Key-Timestamp"], sig = b64urlDecode(headers["X-Key-Signature"]);
  if (!/^\d+$/.test(String(ts)) || sig.length !== 64) { return false; }
  const msg = method + "|" + pathWithQuery + "|" + sha256hex(body || "") + "|" + ts;
  return crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, pub, sig, enc(msg));
}

module.exports = { fakeIndexedDB, fakeStorage, scriptFetch, streamFrom, b64urlDecode, sha256hex, verifyProof, enc };
