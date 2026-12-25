// Tiny API client shared by the popup and the options page. Settings live in extension storage only.
(function (root) {
  "use strict";
  var api = root.browser || root.chrome;
  // oauth.js and keystore.js load before this file (script tags); under node they are required.
  var O = root.SGOAuth || (typeof require === "function" ? require("./oauth.js") : null);
  var KS = root.SGKeystore || (typeof require === "function" ? require("./keystore.js") : null);
  function noop() {}

  function normaliseServer(s) {
    s = String(s || "").trim().replace(/\/+$/, "");
    if (!s || /^https?:\/*$/i.test(s)) { return ""; }                    // nothing after the scheme ("https://")
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(s) && !/^https?:\/\//i.test(s)) { return ""; }   // ftp://, file:// ...
    if (!/^https?:\/\//i.test(s)) { s = "https://" + s; }
    try { var u = new URL(s); return u.hostname ? u.origin : ""; } catch (e) { return ""; }
  }

  // Plain http carries the bearer token in the clear, so it is only accepted for this machine or a private network.
  function isPrivateHost(h) {
    h = String(h || "").replace(/^\[|\]$/g, "").toLowerCase();
    if (h === "localhost" || h.slice(-10) === ".localhost" || h === "::1" || /\.(local|lan|internal)$/.test(h)) { return true; }
    var m = /^(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(h);
    if (!m) { return false; }
    var a = +m[1], b = +m[2];
    return a === 127 || a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31);
  }
  // "" when the server may be used, else the message to show.
  function serverProblem(server) {
    var u;
    try { u = new URL(server); } catch (e) { return "Enter the server address, for example sms.example.com."; }
    if (u.protocol === "https:") { return ""; }
    if (u.protocol === "http:" && isPrivateHost(u.hostname)) { return ""; }
    return "Plain http:// is only allowed for this computer or a private network (localhost, 192.168.x.x, 10.x.x.x, .local). Use https:// so the token is not sent in the clear.";
  }

  // {server, token, token_id?, bound?, thumbprint?}: bound:true means the token only works with this browser's key `thumbprint`.
  function load() {
    return new Promise(function (ok) { api.storage.local.get(["server", "token", "token_id", "bound", "thumbprint"], function (v) { ok(v || {}); }); });
  }
  function save(server, token, tokenId, thumbprint) {
    var v = { server: server, token: token }, drop = [];
    if (tokenId) { v.token_id = tokenId; } else { drop.push("token_id"); }
    if (thumbprint) { v.bound = true; v.thumbprint = thumbprint; } else { drop.push("bound", "thumbprint"); }
    // a token saved without an id (manual path) must not keep the previous token's id (sign out would revoke the wrong one),
    // and an unbound token must not keep the previous token's binding (every request would carry a useless proof)
    return new Promise(function (ok) {
      api.storage.local.set(v, function () { if (!drop.length) { ok(); } else { api.storage.local.remove(drop.length === 1 ? drop[0] : drop, ok); } });
    });
  }
  // Forget the token (its id and binding) but keep the server, so sign-in is offered again.
  function clearToken() {
    return new Promise(function (ok) { api.storage.local.remove(["token", "token_id", "bound", "thumbprint"], ok); });
  }
  function dropKey(thumbprint) { return thumbprint ? KS.remove(thumbprint).catch(noop) : Promise.resolve(); }
  // storage.session is memory-only: the phone sign-in request id and poll secret live here, never in a URL.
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

  var MSG_REBIND = "This browser's key no longer matches the token. Sign in again.";
  var MSG_SKEW = "Your computer's clock is off by more than 5 minutes. Correct it and try again.";

  // Proof of possession for a bound token (spec 3.4): X-Key-Timestamp and X-Key-Signature over METHOD|path?query|sha256hex(body)|ts.
  async function proofFor(signFn, server, method, path, bodyStr) {
    return O.proofHeaders(method, O.wirePath(server, path), O.utf8(bodyStr || ""), signFn, Date.now());
  }

  // One request with the given config (the stored one, or a previous one being revoked).
  // Error kinds: network | auth (plain 401) | rebind (key_proof_required/invalid, or the key is gone) | clock (key_proof_skew) | keystore | api.
  async function callWith(cfg, method, path, body) {
    var bodyStr = body ? JSON.stringify(body) : undefined;
    var headers = Object.assign({ Authorization: "Bearer " + cfg.token }, body ? { "Content-Type": "application/json" } : {});
    if (cfg.bound) {
      try { Object.assign(headers, await proofFor(KS.signer(cfg.thumbprint), cfg.server, method, path, bodyStr)); }
      catch (e) {
        if (e && e.code === "key_missing") { throw { kind: "rebind", status: 0, code: "key_missing", message: MSG_REBIND }; }
        throw { kind: "keystore", status: 0, code: "keystore", message: "This browser could not use its key for the extension. Try again." };
      }
    }
    var res;
    try {
      res = await fetch(cfg.server + path, { method: method, headers: headers, body: bodyStr, credentials: "omit" });
    } catch (e) {
      throw { kind: "network", message: "Cannot reach the server (or access to it was not granted)." };
    }
    var data = null;
    try { data = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) {
      var code = (data && data.error) || String(res.status);
      throw { kind: authKind(res.status, code), status: res.status, code: code, message: describe(res.status, code, data) };
    }
    return data;
  }
  function authKind(status, code) {
    if (status !== 401) { return "api"; }
    if (code === "key_proof_skew") { return "clock"; }
    if (code === "key_proof_required" || code === "key_proof_invalid") { return "rebind"; }
    return "auth";
  }

  async function call(method, path, body) {
    var cfg = await load();
    if (!cfg.server || !cfg.token) { throw { kind: "setup", message: "Open the extension settings first." }; }
    var bad = serverProblem(cfg.server);
    if (bad) { throw { kind: "setup", message: bad }; }
    try { return await callWith(cfg, method, path, body); }
    catch (e) {
      // The token cannot be used from this browser any more: drop it (and the useless key) so sign-in is offered with the reason.
      if (e && e.kind === "rebind") { await clearToken(); await dropKey(cfg.thumbprint); }
      throw e;
    }
  }

  function describe(status, code, data) {
    if (status === 401 && code === "key_proof_skew") { return MSG_SKEW; }
    if (status === 401 && (code === "key_proof_required" || code === "key_proof_invalid")) { return MSG_REBIND; }
    if (status === 401) { return "The token was rejected. Create a new one in the web app (API tokens)."; }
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

  // ---- Phone sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md section 3.1, 6) ----

  // Phone sign-in only starts against https, or plain http on this machine / a private network.
  function hostAllowedForSignin(server) { return serverProblem(server) === ""; }

  // The label shown on the phone: 1-40 chars from [A-Za-z0-9 ._()-].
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

  function describePhone(status, code) {
    if (code === "phone_signin_disabled") { return "This server does not offer phone sign-in. Use an API token."; }
    if (code === "invalid_identifier") { return "Enter an email address or a mobile number."; }
    if (code === "setup_required") { return "The server is not set up yet."; }
    if (status === 429 || code === "rate_limited") { return "Too many attempts. Wait a minute and try again."; }
    if (status === 401) { return "That code was not accepted."; }
    if (status === 410) { return "The request expired. Start again."; }
    if (status === 404) { return "This sign-in request is no longer valid. Start again."; }
    if (status === 409) { return "This sign-in request cannot be completed. Start again."; }
    return "Sign-in failed (" + code + "). Try again.";
  }

  // Unauthenticated call to `server`. `secret` goes in the X-Login-Secret header, never in the URL.
  // opts: {sign(bytes) -> b64url: add a key proof over the exact body sent, describe(status, code): error wording}.
  async function publicCall(server, method, path, body, secret, opts) {
    opts = opts || {};
    var headers = {}, bodyStr = body ? JSON.stringify(body) : undefined;
    if (body) { headers["Content-Type"] = "application/json"; }
    if (secret) { headers["X-Login-Secret"] = secret; }
    if (opts.sign) {
      try { Object.assign(headers, await proofFor(opts.sign, server, method, path, bodyStr)); }
      catch (e) { throw { kind: "keystore", status: 0, code: "keystore", message: "This browser could not use its key for the extension. Start again." }; }
    }
    var res;
    try {
      res = await fetch(server + path, { method: method, headers: headers, body: bodyStr, credentials: "omit", cache: "no-store" });
    } catch (e) {
      throw { kind: "network", message: "Cannot reach the server (or access to it was not granted)." };
    }
    var data = null;
    try { data = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) {
      var code = (data && data.error) || String(res.status);
      var ra = res.headers && res.headers.get ? Number(res.headers.get("Retry-After")) : NaN;
      throw { kind: "api", status: res.status, code: code, retryAfter: isFinite(ra) && ra > 0 ? ra : 0, message: (opts.describe || describePhone)(res.status, code) };
    }
    return data || {};
  }
  function reqPath(id, tail) { return "/api/v1/auth/phone/" + encodeURIComponent(id) + "/" + tail; }

  var TERMINAL = { approved: 1, awaiting_code: 1, denied: 1, expired: 1, cancelled: 1, superseded: 1, completed: 1, suspended: 1 };

  // Poll status until it leaves "pending". onStatus(data) is called for every answer. Transient failures (network,
  // 5xx, 429 with Retry-After) back off and retry; after maxFailures in a row the error is thrown. A 404 (unknown
  // request or wrong secret) ends the poll. opts: intervalMs, maxFailures, sleep(ms), shouldStop().
  async function phonePoll(server, id, secret, opts) {
    opts = opts || {};
    var interval = opts.intervalMs || 2000, max = opts.maxFailures || 5, fails = 0;
    var sleep = opts.sleep || function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
    for (;;) {
      if (opts.shouldStop && opts.shouldStop()) { return { status: "stopped" }; }
      var d;
      try {
        d = await publicCall(server, "GET", reqPath(id, "status"), null, secret);
      } catch (e) {
        if (e.kind === "api" && e.status === 404) { throw e; }
        if (++fails >= max) { throw e; }
        await sleep(e.retryAfter ? e.retryAfter * 1000 : Math.min(interval * Math.pow(2, fails), 30000));
        continue;
      }
      fails = 0;
      if (opts.onStatus) { opts.onStatus(d); }
      if (TERMINAL[d.status]) { return d; }
      await sleep(interval);
    }
  }

  // ---- Sign in with your account: OAuth 2.0 authorization code + PKCE, key-bound token (spec 2026-12-26 sections 3.3, 4) ----

  function describeOAuth(status, code) {
    if (code === "invalid_grant") { return "The sign-in was not accepted (it may have taken too long). Start again."; }
    if (status === 429 || code === "rate_limited") { return "Too many attempts. Wait a minute and try again."; }
    if (status === 404 || status === 405) { return "This server does not offer account sign-in for the extension. Use phone approval or an API token."; }
    if (status >= 500) { return "The server had a problem. Try again later."; }
    return "The server refused the sign-in (" + code + "). Start again.";
  }
  var FLOW = {
    closed: "The sign-in window was closed before signing in finished.",
    unreachable: "Could not open the server's sign-in page. Check the server address and the connection.",
    access_denied: "Access was not allowed on the server's sign-in page.",
    state_mismatch: "The sign-in answer did not belong to this request. Start again.",
    invalid_response: "The server's answer was not usable. Start again.",
    no_identity: "This browser cannot open a sign-in window for extensions. Use phone approval or an API token.",
    no_keystore: "This browser cannot keep a private key for the extension (site data may be blocked). Use an API token.",
    server_error: "The server had a problem. Try again later.",
    temporarily_unavailable: "The server had a problem. Try again later."
  };
  function describeFlow(code) { return FLOW[code] || "The server refused the sign-in (" + code + "). Start again."; }
  function flowFail(code) { return { kind: "oauth", code: code, message: describeFlow(code) }; }

  // POST /oauth/token: JSON body, proof over POST|/oauth/token|sha256hex(body)|ts with the new key. key: a keystore record.
  async function oauthToken(server, p, key) {
    var d = await publicCall(server, "POST", "/oauth/token", {
      grant_type: "authorization_code", code: p.code, code_verifier: p.verifier, redirect_uri: p.redirectUri,
      client_id: O.CLIENT_ID, public_key: key.publicRaw
    }, null, { sign: function (bytes) { return KS.sign(key, bytes); }, describe: describeOAuth });
    if (typeof d.access_token !== "string" || !/^smsgw_/.test(d.access_token) || d.token_type !== "key-bound" || d.key_thumbprint !== key.thumbprint) {
      throw flowFail("invalid_response");
    }
    return d;
  }

  // Best effort: revoke a token that was just replaced (with its proof when bound), then delete its key. Never throws.
  async function retire(prev) {
    if (prev && prev.token && prev.server && !serverProblem(prev.server)) {
      try { await callWith(prev, "DELETE", "/api/v1/tokens/current"); } catch (e) { /* offline, no access or already revoked */ }
    }
    if (prev) { await dropKey(prev.thumbprint); }
  }

  // The whole flow; the caller has checked the server and obtained host access. opts: {label, onAuthorized()}.
  // Stores {server, token, token_id, bound:true, thumbprint}. Rejects with {kind:"oauth"|"api"|"network"|"keystore", message}.
  async function oauthSignIn(server, opts) {
    opts = opts || {};
    var ident = api.identity;
    if (!ident || typeof ident.launchWebAuthFlow !== "function" || typeof ident.getRedirectURL !== "function") { throw flowFail("no_identity"); }
    var key;
    try { key = await KS.newKey(); } catch (e) { throw flowFail("no_keystore"); }   // a new key for every registration
    var stored = false;
    try {
      var verifier = O.newVerifier(), state = O.newState(), redirectUri = ident.getRedirectURL();
      var url = O.authorizeUrl(server, { redirectUri: redirectUri, state: state, challenge: await O.challengeFor(verifier),
        thumbprint: key.thumbprint, label: sanitiseLabel(opts.label) });
      var answer;
      try { answer = await ident.launchWebAuthFlow({ url: url, interactive: true }); } catch (e) { throw flowFail(O.flowError(e)); }
      if (!answer) { throw flowFail("closed"); }
      var r = O.parseRedirect(answer, state);
      if (r.error) { throw flowFail(r.error); }
      if (opts.onAuthorized) { opts.onAuthorized(); }
      var d = await oauthToken(server, { code: r.code, verifier: verifier, redirectUri: redirectUri }, key);
      var prev = await load();
      await save(server, d.access_token, d.token_id, key.thumbprint);
      stored = true;
      if (prev.token && prev.token !== d.access_token) { await retire(prev); } else if (prev.thumbprint && prev.thumbprint !== key.thumbprint) { await dropKey(prev.thumbprint); }
      return { token_id: d.token_id, label: d.label, thumbprint: key.thumbprint };
    } catch (e) {
      if (!stored) { await dropKey(key.thumbprint); }
      throw e;
    }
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
    messageText: messageText,
    hostAllowedForSignin: hostAllowedForSignin, sanitiseLabel: sanitiseLabel, defaultLabel: defaultLabel,
    describePhone: describePhone, publicCall: publicCall, phonePoll: phonePoll, clearToken: clearToken,
    sessionGet: sessionGet, sessionSet: sessionSet, sessionRemove: sessionRemove,
    phoneMethods: function (server) { return publicCall(server, "GET", "/api/v1/auth/methods"); },
    // publicKey: the b64url public point of the key the token will be bound to (spec 3.5, 6.2: required by current servers).
    phoneStart: function (server, identifier, label, publicKey) {
      var body = { identifier: identifier, client: "extension", label: sanitiseLabel(label) };
      if (publicKey) { body.public_key = publicKey; }
      return publicCall(server, "POST", "/api/v1/auth/phone/start", body);
    },
    phoneStatus: function (server, id, secret) { return publicCall(server, "GET", reqPath(id, "status"), null, secret); },
    phoneResend: function (server, id, secret) { return publicCall(server, "POST", reqPath(id, "resend"), {}, secret); },
    phoneCancel: function (server, id, secret) { return publicCall(server, "POST", reqPath(id, "cancel"), {}, secret); },
    // extra: {} | {code} | {recovery_code} | {replaces_token}. A token answer is stored; {totp_required} is returned as is.
    // thumbprint: the key sent at start; complete then carries its proof, and a key-bound answer is stored as bound to it.
    phoneComplete: async function (server, id, secret, extra, thumbprint) {
      var d = await publicCall(server, "POST", reqPath(id, "complete"), Object.assign({}, extra || {}), secret,
        thumbprint ? { sign: KS.signer(thumbprint) } : {});
      if (d.token) {
        var prev = await load(), bound = !!thumbprint && d.token_type === "key-bound";
        await save(server, d.token, d.token_id, bound ? thumbprint : null);
        if (thumbprint && !bound) { await dropKey(thumbprint); }          // an older server issued an unbound token
        if (prev.thumbprint && prev.thumbprint !== thumbprint) { await dropKey(prev.thumbprint); }   // replaces_token revoked it
      }
      return d;
    },
    oauthToken: oauthToken, oauthSignIn: oauthSignIn, describeOAuth: describeOAuth, describeFlow: describeFlow, retire: retire,
    useKeystore: function (ks) { KS = ks; }, keystore: function () { return KS; },
    // "Lost your authenticator?": the totp_required answer of complete carries a half-login challenge; the same endpoint as
    // the web login asks for an email recovery link with it (202 whatever the account; 401 challenge_expired/invalid_challenge).
    phoneEmailRecovery: function (server, challenge) {
      return publicCall(server, "POST", "/api/v1/auth/login/totp/email-recovery", { challenge: challenge });
    },
    // Revoke the stored token on the server (best effort), then forget it locally whatever the answer was.
    // A bound token's revoke carries the key proof; the key is deleted afterwards.
    signOut: async function () {
      var cfg = await load(), revoked = false;
      if (cfg.server && cfg.token && !serverProblem(cfg.server)) {
        try { await callWith(cfg, "DELETE", "/api/v1/tokens/current"); revoked = true; } catch (e) { /* offline, no access or already revoked */ }
      }
      await clearToken();
      await dropKey(cfg.thumbprint);
      return { revoked: revoked };
    },

    messagesPath: messagesPath, inflight: inflight, describe: describe, call: call,
    normaliseServer: normaliseServer, serverProblem: serverProblem, load: load, save: save,
    send: function (to, text, opts) { return call("POST", "/api/v1/messages", Object.assign({ to: to, text: text }, opts || {})); },
    devices: function () { return call("GET", "/api/v1/devices"); },
    conversations: function () { return call("GET", "/api/v1/conversations"); },
    messages: function (number, limit, after) { return call("GET", messagesPath(number, limit, after)); },
    // Every page of the merged contact book (names for display); the caller treats any failure as "no names".
    contacts: async function () {
      var out = [], cursor = "";
      for (var i = 0; i < 10; i++) {
        var d = await call("GET", "/api/v1/contacts?limit=1000" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
        out = out.concat(d.contacts || []);
        if (!d.next_cursor) { break; }
        cursor = d.next_cursor;
      }
      return out;
    },
    job: function (id) { return call("GET", "/api/v1/messages/" + encodeURIComponent(id)); },
    hasAccess: function (server) {
      return new Promise(function (ok) { api.permissions.contains({ origins: [server + "/*"] }, ok); });
    },
    requestAccess: function (server) {
      return new Promise(function (ok) { api.permissions.request({ origins: [server + "/*"] }, ok); });
    }
  };
  if (typeof module !== "undefined" && module.exports) { module.exports = client; } else { root.SGClient = client; }
})(typeof self !== "undefined" ? self : this);
