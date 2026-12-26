// Tiny API client shared by the popup, the options page and the sign-in tab. Settings live in extension storage only.
// The extension signs in only with OAuth 2.0 + PKCE, the code granted by approval on the registered phone
// (docs/superpowers/specs/2026-12-26-extension-oauth-design.md section 9), and every token it holds is bound to a
// non-extractable key of this browser: no request is ever made without that key's proof.
(function (root) {
  "use strict";
  var api = root.browser || root.chrome;
  // oauth.js and keystore.js load before this file (script tags); under node they are required.
  var O = root.SGOAuth || (typeof require === "function" ? require("./oauth.js") : null);
  var KS = root.SGKeystore || (typeof require === "function" ? require("./keystore.js") : null);
  // phoneoauth.js (the server's phone-approval routes) loads before this file too.
  var PO = root.SGPhoneOAuth || (typeof require === "function" ? require("./phoneoauth.js") : null);
  // contactcache.js loads before this file too: the encrypted contact cache is wiped with the token (spec 8.3).
  var CC = root.SGContactCache || (typeof require === "function" ? require("./contactcache.js") : null);
  function noop() {}

  // "sms.example.com", "https://Sms.Example.com/app?x" -> "https://sms.example.com" (origin: lowercase host, port kept, no path or
  // query). An http:// origin is returned as such so serverProblem can say why it is refused; anything else gives "".
  function normaliseServer(s) {
    s = String(s || "").trim().replace(/\/+$/, "");
    if (!s || /^https?:\/*$/i.test(s)) { return ""; }                    // nothing after the scheme ("https://")
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(s) && !/^https?:\/\//i.test(s)) { return ""; }   // ftp://, file:// ...
    if (!/^https?:\/\//i.test(s)) { s = "https://" + s; }
    try { var u = new URL(s); return u.hostname ? u.origin : ""; } catch (e) { return ""; }
  }
  // "" when the server may be used, else the message to show. https only: the token never travels in the clear.
  function serverProblem(server) {
    var u;
    try { u = new URL(server); } catch (e) { return "Enter the server address, for example sms.example.com."; }
    if (u.protocol === "https:" && u.hostname) { return ""; }
    if (u.protocol === "http:") { return "Use https://. Plain http:// is not allowed."; }
    return "Enter the server address, for example sms.example.com.";
  }

  // {server, token, token_id, bound:true, thumbprint}. The server stays after sign out so the sign-in tab can offer it again.
  function load() {
    return new Promise(function (ok) { api.storage.local.get(["server", "token", "token_id", "bound", "thumbprint"], function (v) { ok(v || {}); }); });
  }
  // A config the extension may use: a token bound to a key of this browser (there is no other kind).
  function signedIn(cfg) { return !!(cfg && cfg.server && cfg.token && cfg.bound === true && cfg.thumbprint); }
  function save(server, token, tokenId, thumbprint) {
    var v = { server: server, token: token, bound: true, thumbprint: thumbprint };
    if (tokenId) { v.token_id = tokenId; }
    return new Promise(function (ok) {
      api.storage.local.set(v, function () { if (tokenId) { ok(); } else { api.storage.local.remove("token_id", ok); } });
    });
  }
  // Forget the token, its id and binding but keep the server, so sign-in is offered again for it. The contact cache (data and its
  // AES key) goes with it: sign out, a plain 401 (forget) and a key mismatch drop all come through here.
  function clearToken() {
    return new Promise(function (ok) { api.storage.local.remove(["token", "token_id", "bound", "thumbprint"], ok); })
      .then(function () { return CC.wipe(); });
  }
  function dropKey(thumbprint) { return thumbprint ? KS.remove(thumbprint).catch(noop) : Promise.resolve(); }

  var MSG_REBIND = "This browser's key no longer matches the token. Sign in again.";
  var MSG_SKEW = "Your computer's clock is off by more than 5 minutes. Correct it and try again.";
  var MSG_NETWORK = "Cannot reach the server (or access to it was not granted).";

  // Proof of possession (spec 3.3, 3.4): X-Key-Timestamp and X-Key-Signature over METHOD|path?query|sha256hex(body)|ts.
  function proofFor(signFn, server, method, path, bodyStr) {
    return O.proofHeaders(method, O.wirePath(server, path), O.utf8(bodyStr || ""), signFn, Date.now());
  }

  // One signed request with the given config (the stored one, or a previous one being revoked) -> the Response. opts: {headers,
  // signal, cache, raw}. raw: {bytes: Uint8Array, type} sends those bytes as the body (a picture upload) and the proof covers
  // sha256 of exactly them. Error kinds: setup | network | auth (plain 401) | rebind (key_proof_required/invalid, or the key is
  // gone) | clock (key_proof_skew) | keystore | api.
  async function request(cfg, method, path, body, opts) {
    opts = opts || {};
    if (!signedIn(cfg)) { throw { kind: "setup", message: "Sign in first." }; }
    var bad = serverProblem(cfg.server);
    if (bad) { throw { kind: "setup", message: bad }; }
    var raw = opts.raw || null;
    var bodyStr = raw ? undefined : body ? JSON.stringify(body) : undefined;
    var type = raw ? { "Content-Type": raw.type } : body ? { "Content-Type": "application/json" } : {};
    var headers = Object.assign({ Authorization: "Bearer " + cfg.token }, type, opts.headers || {});
    try {
      Object.assign(headers, raw ? await O.proofHeaders(method, O.wirePath(cfg.server, path), raw.bytes, KS.signer(cfg.thumbprint), Date.now())
                                 : await proofFor(KS.signer(cfg.thumbprint), cfg.server, method, path, bodyStr));
    }
    catch (e) {
      if (e && e.code === "key_missing") { throw { kind: "rebind", status: 0, code: "key_missing", message: MSG_REBIND }; }
      throw { kind: "keystore", status: 0, code: "keystore", message: "This browser could not use its key for the extension. Try again." };
    }
    var init = { method: method, headers: headers, body: raw ? raw.bytes : bodyStr, credentials: "omit" };
    if (opts.signal) { init.signal = opts.signal; }
    if (opts.cache) { init.cache = opts.cache; }
    try { return await fetch(cfg.server + path, init); }
    catch (e) {
      if (opts.signal && opts.signal.aborted) { throw { kind: "aborted", message: "" }; }
      throw { kind: "network", message: MSG_NETWORK };
    }
  }
  function refused(res, data) {
    var code = (data && data.error) || String(res.status);
    return { kind: authKind(res.status, code), status: res.status, code: code, detail: (data && data.detail) || "", message: describe(res.status, code, data) };
  }
  // opts.full: resolve {status, etag, data} and let a 304 through (conditional GET); otherwise the parsed JSON body.
  async function callWith(cfg, method, path, body, opts) {
    var res = await request(cfg, method, path, body, opts);
    var etag = res.headers && typeof res.headers.get === "function" ? res.headers.get("ETag") : null;
    if (opts && opts.full && res.status === 304) { return { status: 304, etag: etag, data: null }; }
    var data = null;
    try { data = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) { throw refused(res, data); }
    return opts && opts.full ? { status: res.status, etag: etag, data: data } : data;
  }
  function authKind(status, code) {
    if (status !== 401) { return "api"; }
    if (code === "key_proof_skew") { return "clock"; }
    if (code === "key_proof_required" || code === "key_proof_invalid") { return "rebind"; }
    return "auth";
  }

  async function call(method, path, body, opts) {
    var cfg = await load();
    try { return await callWith(cfg, method, path, body, opts); }
    catch (e) {
      // The token cannot be used from this browser any more: drop it (and the useless key) so sign-in is offered with the reason.
      if (e && e.kind === "rebind") { await clearToken(); await dropKey(cfg.thumbprint); }
      throw e;
    }
  }

  function describe(status, code, data) {
    if (status === 401 && code === "key_proof_skew") { return MSG_SKEW; }
    if (status === 401 && (code === "key_proof_required" || code === "key_proof_invalid")) { return MSG_REBIND; }
    if (status === 401) { return "The server no longer accepts this sign-in. Sign in again."; }
    if (status === 403 && (code === "extension_token_route_not_allowed" || code === "extension_token_origin")) { return "This token cannot do that."; }
    if (code === "no_connected_device") { return (data && data.detail) || "No phone is connected."; }
    if (code === "device_not_connected") { return "The chosen phone is not connected."; }
    if (code === "bad_number") { return "That is not a valid phone number."; }
    if (code === "empty_text") { return "Type a message first."; }
    if (code === "text_too_long") { return "The message is too long (1600 characters at most)."; }
    if (code === "rate_limited" || status === 429) { return "Too many requests. Try again in a minute."; }
    if (code === "push_unavailable") { return "The server cannot reach the phone (push is not configured)."; }
    return "The server refused the request (" + code + ").";
  }

  // Path of a thread request: the newest page first (order=desc); `after` is the previous page's next_cursor.
  function messagesPath(number, limit, after) {
    return "/api/v1/messages?conversation=" + encodeURIComponent(number) + "&order=desc&limit=" + (limit || 50) +
      (after ? "&after=" + encodeURIComponent(after) : "");
  }

  // Wrap an async function so a call made while the previous one is still pending is ignored (returns undefined).
  function inflight(fn) {
    var busy = false;
    return async function () {
      if (busy) { return undefined; }
      busy = true;
      try { return await fn.apply(this, arguments); } finally { busy = false; }
    };
  }

  // The label shown on the consent page and in the token label: 1-40 chars from [A-Za-z0-9 ._()-].
  function sanitiseLabel(s) {
    s = String(s || "").replace(/[^A-Za-z0-9 ._()-]/g, " ").replace(/\s+/g, " ").trim().slice(0, 40).trim();
    return s || "Browser";
  }
  function defaultLabel(ua) {
    ua = String(ua || "");
    var b = /Firefox\//.test(ua) ? "Firefox" : /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
    var o = /Android/.test(ua) ? "Android" : /Windows/.test(ua) ? "Windows" : /Mac OS X|Macintosh/.test(ua) ? "macOS" : /Linux|X11/.test(ua) ? "Linux" : "";
    return sanitiseLabel(o ? b + " on " + o : b);
  }

  // ---- Sign in with your phone: OAuth 2.0 + PKCE, the authorization code granted by approval on the registered phone and
  // redeemed at /oauth/token with the key proof (spec sections 3.3, 9). Every server-shape assumption is in phoneoauth.js. ----

  var MSG_KEYSTORE = "This browser cannot keep a private key for the extension (site data may be blocked).";
  var MSG_BAD_ANSWER = "The server's answer was not usable. Start again.";
  function badAnswer() { return { kind: "api", status: 200, code: "invalid_response", message: MSG_BAD_ANSWER }; }

  function describeOAuth(status, code) {
    if (code === "invalid_grant") { return "The sign-in was not accepted (it may have taken too long). Start again."; }
    if (status === 429 || code === "rate_limited") { return "Too many attempts. Wait a minute and try again."; }
    if (status === 404 || status === 405) { return "This server does not offer sign-in for the extension."; }
    if (status >= 500) { return "The server had a problem. Try again later."; }
    return "The server refused the sign-in (" + code + "). Start again.";
  }

  // storage.session is memory only: the phone request id, poll secret and PKCE verifier live there, never in storage.local or a URL.
  function sessionGet(key) {
    return new Promise(function (ok) {
      if (!api.storage.session) { ok(undefined); return; }
      api.storage.session.get(key, function (v) { ok(v ? v[key] : undefined); });
    });
  }
  function sessionSet(key, value) {
    return new Promise(function (ok) {
      if (!api.storage.session) { ok(); return; }
      var o = {}; o[key] = value; api.storage.session.set(o, ok);
    });
  }
  function sessionRemove(key) {
    return new Promise(function (ok) { if (!api.storage.session) { ok(); return; } api.storage.session.remove(key, ok); });
  }

  // A token-less request to `server`. `secret` goes in the X-Login-Secret header, never in the URL or the body.
  async function publicCall(server, method, path, body, secret) {
    var headers = {}, bodyStr = body ? JSON.stringify(body) : undefined;
    if (body) { headers["Content-Type"] = "application/json"; }
    if (secret) { headers[PO.SECRET_HEADER] = secret; }
    var res;
    try { res = await fetch(server + path, { method: method, headers: headers, body: bodyStr, credentials: "omit", cache: "no-store" }); }
    catch (e) { throw { kind: "network", message: MSG_NETWORK }; }
    var data = null;
    try { data = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) {
      var code = (data && data.error) || String(res.status);
      var ra = res.headers && typeof res.headers.get === "function" ? Number(res.headers.get("Retry-After")) : NaN;
      throw { kind: "api", status: res.status, code: code, retryAfter: isFinite(ra) && ra > 0 ? ra : 0, message: PO.describe(res.status, code) };
    }
    return data || {};
  }

  // A new key for this registration (never an old one). Rejects {kind:"keystore", code:"no_keystore"}.
  async function newSignInKey() {
    try { return await KS.newKey(); } catch (e) { throw { kind: "keystore", status: 0, code: "no_keystore", message: MSG_KEYSTORE }; }
  }

  // p: {identifier, challenge, thumbprint, label} -> {id, secret, number, expiresIn, intervalMs}
  async function phoneStart(server, p) {
    var d = await publicCall(server, "POST", PO.START, PO.startBody({ clientId: O.CLIENT_ID, identifier: p.identifier,
      challenge: p.challenge, thumbprint: p.thumbprint, label: sanitiseLabel(p.label) }));
    var r = PO.parseStart(d);
    if (!r) { throw badAnswer(); }
    return r;
  }
  function phoneStatus(server, id, secret) { return publicCall(server, "GET", PO.statusPath(id), null, secret); }

  // Poll status until it leaves "pending". onStatus(data) sees every answer. Transient failures (network, 5xx, 429 with
  // Retry-After) back off and retry; after maxFailures in a row the error is thrown. A 404 (unknown request or wrong secret) ends
  // the poll at once. opts: intervalMs, maxFailures, sleep(ms), shouldStop(), onStatus(d).
  async function phonePoll(server, id, secret, opts) {
    opts = opts || {};
    var interval = opts.intervalMs || PO.POLL_DEFAULT_MS, max = opts.maxFailures || 5, fails = 0;
    var sleep = opts.sleep || function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
    for (;;) {
      if (opts.shouldStop && opts.shouldStop()) { return { status: "stopped" }; }
      var d;
      try { d = await phoneStatus(server, id, secret); }
      catch (e) {
        if (e.kind === "api" && e.status === 404) { throw e; }
        if (++fails >= max) { throw e; }
        await sleep(e.retryAfter ? e.retryAfter * 1000 : Math.min(interval * Math.pow(2, fails), 30000));
        continue;
      }
      fails = 0;
      if (opts.shouldStop && opts.shouldStop()) { return { status: "stopped" }; }
      if (opts.onStatus) { opts.onStatus(d); }
      if (PO.isTerminal(d.status)) { return d; }
      await sleep(interval);
    }
  }

  // extra: {} | {code} | {recovery_code} -> {code} (the authorization code) | {totp, emailRecovery, challenge}. Stores nothing.
  async function phoneComplete(server, id, secret, extra) {
    var r = PO.parseComplete(await publicCall(server, "POST", PO.completePath(id), PO.completeBody(extra), secret));
    if (!r) { throw badAnswer(); }
    return r;
  }
  // "Lost your authenticator?": the half-login challenge of the totp answer asks for an email recovery link (202 whatever the account).
  function phoneEmailRecovery(server, challenge) { return publicCall(server, "POST", PO.EMAIL_RECOVERY, { challenge: challenge }); }

  // POST /oauth/token: JSON body, proof over POST|/oauth/token|sha256hex(body)|ts with the new key. key: a keystore record.
  async function oauthToken(server, p, key) {
    var path = "/oauth/token", bodyStr = JSON.stringify({
      grant_type: "authorization_code", code: p.code, code_verifier: p.verifier, redirect_uri: p.redirectUri,
      client_id: O.CLIENT_ID, public_key: key.publicRaw
    });
    var headers = { "Content-Type": "application/json" };
    try { Object.assign(headers, await proofFor(function (bytes) { return KS.sign(key, bytes); }, server, "POST", path, bodyStr)); }
    catch (e) { throw { kind: "keystore", status: 0, code: "keystore", message: "This browser could not use its key for the extension. Start again." }; }
    var res;
    try { res = await fetch(server + path, { method: "POST", headers: headers, body: bodyStr, credentials: "omit", cache: "no-store" }); }
    catch (e) { throw { kind: "network", message: MSG_NETWORK }; }
    var d = null;
    try { d = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) {
      var code = (d && d.error) || String(res.status);
      throw { kind: "api", status: res.status, code: code, message: describeOAuth(res.status, code) };
    }
    if (!d || typeof d.access_token !== "string" || !/^smsgw_/.test(d.access_token) || d.token_type !== "key-bound" || d.key_thumbprint !== key.thumbprint) {
      throw badAnswer();
    }
    return d;
  }

  // Best effort: revoke a token that was just replaced (with its own key's proof), then delete its key. Never throws.
  async function retire(prev) {
    if (signedIn(prev)) {
      try { await callWith(prev, "DELETE", "/api/v1/tokens/current"); } catch (e) { /* offline, no access or already revoked */ }
    }
    if (prev) { await dropKey(prev.thumbprint); }
  }

  // Store a new registration: {server, token, token_id, bound:true, thumbprint}; the old contact cache is wiped first and a
  // previous token is revoked (best effort) with its key deleted.
  async function storeSignIn(server, d, key) {
    var prev = await load();
    await CC.wipe();   // a new registration (maybe another server): the old cache could not be opened any more anyway
    await save(server, d.access_token, d.token_id, key.thumbprint);
    if (prev.token && prev.token !== d.access_token) { await retire(prev); } else if (prev.thumbprint && prev.thumbprint !== key.thumbprint) { await dropKey(prev.thumbprint); }
    return { token_id: d.token_id, label: d.label, thumbprint: key.thumbprint };
  }

  // The code granted by the phone approval -> the token, stored. thumbprint: the key made for this sign-in (sent at start).
  async function redeemPhoneCode(server, code, verifier, thumbprint) {
    var key = await KS.get(thumbprint).catch(function () { return null; });
    if (!key) { throw { kind: "keystore", status: 0, code: "key_missing", message: "This browser's key for this sign-in is gone. Start again." }; }
    var d = await oauthToken(server, { code: code, verifier: verifier, redirectUri: PO.REDIRECT_URI }, key);
    return storeSignIn(server, d, key);
  }

  // MMS entries carry no body text: show the subject and a count instead of an empty bubble.
  function messageText(m) {
    if (m.kind !== "mms") { return m.body || ""; }
    var n = (m.attachments || []).length, parts = [];
    if (m.subject) { parts.push(m.subject); }
    parts.push("[Picture message" + (n ? ": " + n + (n === 1 ? " attachment" : " attachments") : "") + "]");
    if (m.body) { parts.push(m.body); }
    return parts.join("\n");
  }

  var client = {
    messageText: messageText, sanitiseLabel: sanitiseLabel, defaultLabel: defaultLabel, clearToken: clearToken, signedIn: signedIn,
    // The server refused the token (a plain 401): forget the token and its key locally; the server is remembered.
    forget: async function () { var cfg = await load(); await clearToken(); await dropKey(cfg.thumbprint); },
    oauthToken: oauthToken, describeOAuth: describeOAuth, retire: retire, storeSignIn: storeSignIn, redeemPhoneCode: redeemPhoneCode,
    newSignInKey: newSignInKey, publicCall: publicCall, phoneStart: phoneStart, phoneStatus: phoneStatus, phonePoll: phonePoll,
    phoneComplete: phoneComplete, phoneEmailRecovery: phoneEmailRecovery, sessionGet: sessionGet, sessionSet: sessionSet, sessionRemove: sessionRemove,
    useKeystore: function (ks) { KS = ks; CC.useKeystore(ks); }, keystore: function () { return KS; }, cache: CC,
    // Sign out: revoke with the key's proof (best effort), then forget the token, its id and the key. The server is remembered.
    signOut: async function () {
      var cfg = await load(), revoked = false;
      if (signedIn(cfg) && !serverProblem(cfg.server)) {
        try { await callWith(cfg, "DELETE", "/api/v1/tokens/current"); revoked = true; } catch (e) { /* offline, no access or already revoked */ }
      }
      await clearToken();
      await dropKey(cfg.thumbprint);
      return { revoked: revoked };
    },

    messagesPath: messagesPath, inflight: inflight, describe: describe, call: call,
    normaliseServer: normaliseServer, serverProblem: serverProblem, load: load, save: save,
    // opts: the Advanced choices (device_id, sim) and, for an MMS, attachments: [staged ids] (pictures.sendBody builds it).
    send: function (to, text, opts) { return call("POST", "/api/v1/messages", Object.assign({ to: to, text: text }, opts || {})); },
    // Stage one picture (docs/api.md POST /api/v1/attachments): the raw bytes with their type, the key proof over those bytes.
    // data: a Blob or a Uint8Array. -> {id, content_type, size, expires_ts}.
    uploadPicture: async function (data, type, name) {
      var bytes = data instanceof Uint8Array ? data : new Uint8Array(await data.arrayBuffer());
      var h = name ? { "X-Filename": encodeURIComponent(String(name).slice(0, 255)) } : {};
      return call("POST", "/api/v1/attachments", undefined, { raw: { bytes: bytes, type: type }, headers: h, cache: "no-store" });
    },
    devices: function () { return call("GET", "/api/v1/devices"); },
    conversations: function () { return call("GET", "/api/v1/conversations"); },
    messages: function (number, limit, after) { return call("GET", messagesPath(number, limit, after)); },
    // One page of the merged contact book, conditional when etag is given -> {status: 200|304, etag, data}. Only the contact
    // cache (contactcache.js) calls it; the popup never downloads the whole book on open.
    contactsPage: function (cursor, etag) {
      return call("GET", "/api/v1/contacts?limit=1000" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""), undefined,
        { full: true, cache: "no-store", headers: etag ? { "If-None-Match": etag } : {} });
    },
    // The live stream (spec 8.2): GET /api/v1/events with the key proof at connect time, read by live.js. No token drop here:
    // a 401/403 only means "live updates unavailable" (the next normal request decides about the token).
    openEvents: async function (signal) {
      var cfg = await load();
      var res = await request(cfg, "GET", "/api/v1/events", undefined, { signal: signal, cache: "no-store", headers: { Accept: "text/event-stream" } });
      if (!res.ok || !res.body) {
        var data = null;
        try { data = await res.json(); } catch (e) { /* no body */ }
        throw refused(res, data);
      }
      return res;
    },
    job: function (id) { return call("GET", "/api/v1/messages/" + encodeURIComponent(id)); },
    hasAccess: function (server) {
      return new Promise(function (ok) { api.permissions.contains({ origins: [server + "/*"] }, ok); });
    },
    requestAccess: function (server) {
      return new Promise(function (ok) { api.permissions.request({ origins: [server + "/*"] }, ok); });
    }
  };
  CC.useLoadCfg(load);   // a refresh that finishes after a sign out (or a new sign-in) elsewhere writes nothing
  if (typeof module !== "undefined" && module.exports) { module.exports = client; } else { root.SGClient = client; }
})(typeof self !== "undefined" ? self : this);
