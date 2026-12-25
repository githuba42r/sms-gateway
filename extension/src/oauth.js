// Pure helpers for the extension's OAuth 2.0 authorization code + PKCE sign-in and the browser-bound key proofs
// (docs/superpowers/specs/2026-12-26-extension-oauth-design.md sections 2 and 4). No DOM, no storage, no network.
// Never log or display the verifier, the code, a signature or a token.
(function (root) {
  "use strict";
  var CLIENT_ID = "smsgw-extension", SCOPE = "read send";

  function webcrypto() { return root.crypto || globalThis.crypto; }

  function utf8(s) { return new TextEncoder().encode(String(s)); }
  function b64url(bytes) {
    bytes = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    var s = "";
    for (var i = 0; i < bytes.length; i++) { s += String.fromCharCode(bytes[i]); }
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function b64urlDecode(s) {
    s = String(s).replace(/-/g, "+").replace(/_/g, "/");
    while (s.length % 4) { s += "="; }
    var bin = atob(s), out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) { out[i] = bin.charCodeAt(i); }
    return out;
  }
  function randomB64url(n) { var b = new Uint8Array(n); webcrypto().getRandomValues(b); return b64url(b); }
  async function sha256(bytes) { return new Uint8Array(await webcrypto().subtle.digest("SHA-256", bytes)); }
  async function sha256hex(bytes) {
    var h = await sha256(bytes || new Uint8Array(0)), s = "";
    for (var i = 0; i < h.length; i++) { s += (h[i] < 16 ? "0" : "") + h[i].toString(16); }
    return s;
  }

  // PKCE (RFC 7636, S256 only): 64 random bytes -> 86 chars from [A-Za-z0-9_-], inside the 43-128 range.
  function newVerifier() { return randomB64url(64); }
  async function challengeFor(verifier) { return b64url(await sha256(utf8(verifier))); }
  function newState() { return randomB64url(32); }

  // p: {redirectUri, state, challenge, thumbprint, label?, scope?}
  function authorizeUrl(server, p) {
    var q = new URLSearchParams();
    q.set("response_type", "code");
    q.set("client_id", CLIENT_ID);
    q.set("redirect_uri", p.redirectUri);
    q.set("state", p.state);
    q.set("code_challenge", p.challenge);
    q.set("code_challenge_method", "S256");
    q.set("key_thumbprint", p.thumbprint);
    q.set("scope", p.scope || SCOPE);
    if (p.label) { q.set("label", p.label); }
    return String(server).replace(/\/+$/, "") + "/oauth/authorize?" + q.toString();
  }

  // The URL launchWebAuthFlow resolved with -> {code} or {error}. The state is checked first: an answer that does not carry
  // our state (an error included) is not trusted at all. error: state_mismatch | access_denied | <server error code> | invalid_response.
  function parseRedirect(url, state) {
    var u;
    try { u = new URL(String(url)); } catch (e) { return { error: "invalid_response" }; }
    var q = u.searchParams;
    // a fragment answer is not part of the contract, but read it rather than miss an error
    if (!q.has("state") && !q.has("code") && !q.has("error") && u.hash.length > 1) { q = new URLSearchParams(u.hash.slice(1)); }
    if (!state || q.get("state") !== state) { return { error: "state_mismatch" }; }
    var err = q.get("error");
    if (err) { return { error: /^[a-z_]{1,64}$/.test(err) ? err : "invalid_response" }; }
    var code = q.get("code");
    if (!code) { return { error: "invalid_response" }; }
    return { code: code };
  }

  // A rejection of identity.launchWebAuthFlow -> a short code. Chrome: "The user did not approve access.", Firefox:
  // "User cancelled or denied access."; both: "Authorization page could not be loaded."
  function flowError(e) {
    var m = String((e && e.message) || e || "");
    if (/could not be loaded/i.test(m)) { return "unreachable"; }
    if (/did not approve|cancel|closed|denied/i.test(m)) { return "closed"; }
    return "flow_failed";
  }

  // The string a key proof signs: METHOD|<path>[?<query>]|sha256hex(body)|<ts> (spec 3.3, 3.4).
  async function signingString(method, pathWithQuery, bodyBytes, ts) {
    return String(method).toUpperCase() + "|" + pathWithQuery + "|" + (await sha256hex(bodyBytes)) + "|" + ts;
  }
  // signFn(bytes) -> b64url raw r||s. now: milliseconds (Date.now()).
  async function proofHeaders(method, pathWithQuery, bodyBytes, signFn, now) {
    var ts = Math.floor((now == null ? Date.now() : now) / 1000);
    var sig = await signFn(utf8(await signingString(method, pathWithQuery, bodyBytes, ts)));
    return { "X-Key-Timestamp": String(ts), "X-Key-Signature": sig };
  }

  // The path and query exactly as fetch will send them (URL normalisation, no trailing bare "?").
  function wirePath(server, path) { var u = new URL(server + path); return u.pathname + u.search; }

  var oauth = {
    CLIENT_ID: CLIENT_ID, SCOPE: SCOPE,
    utf8: utf8, b64url: b64url, b64urlDecode: b64urlDecode, sha256: sha256, sha256hex: sha256hex,
    newVerifier: newVerifier, challengeFor: challengeFor, newState: newState, authorizeUrl: authorizeUrl,
    parseRedirect: parseRedirect, flowError: flowError, signingString: signingString, proofHeaders: proofHeaders, wirePath: wirePath
  };
  if (typeof module !== "undefined" && module.exports) { module.exports = oauth; } else { root.SGOAuth = oauth; }
})(typeof self !== "undefined" ? self : this);
