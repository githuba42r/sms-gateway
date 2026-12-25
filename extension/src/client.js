// Tiny API client shared by the popup and the options page. Settings live in extension storage only.
(function (root) {
  "use strict";
  var api = root.browser || root.chrome;

  function normaliseServer(s) {
    s = String(s || "").trim().replace(/\/+$/, "");
    if (!s) { return ""; }
    if (!/^https?:\/\//i.test(s)) { s = "https://" + s; }
    try { return new URL(s).origin; } catch (e) { return ""; }
  }

  function load() {
    return new Promise(function (ok) { api.storage.local.get(["server", "token"], function (v) { ok(v || {}); }); });
  }
  function save(server, token) {
    return new Promise(function (ok) { api.storage.local.set({ server: server, token: token }, ok); });
  }

  async function call(method, path, body) {
    var cfg = await load();
    if (!cfg.server || !cfg.token) { throw { kind: "setup", message: "Open the extension settings first." }; }
    var res;
    try {
      res = await fetch(cfg.server + path, {
        method: method,
        headers: Object.assign({ Authorization: "Bearer " + cfg.token }, body ? { "Content-Type": "application/json" } : {}),
        body: body ? JSON.stringify(body) : undefined,
        credentials: "omit"
      });
    } catch (e) {
      throw { kind: "network", message: "Cannot reach the server (or access to it was not granted)." };
    }
    var data = null;
    try { data = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) {
      var code = (data && data.error) || String(res.status);
      throw { kind: res.status === 401 ? "auth" : "api", status: res.status, code: code, message: describe(res.status, code, data) };
    }
    return data;
  }

  function describe(status, code, data) {
    if (status === 401) { return "The token was rejected. Create a new one in the web app (API tokens)."; }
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

  var client = {
    messagesPath: messagesPath, inflight: inflight, describe: describe, call: call,
    normaliseServer: normaliseServer, load: load, save: save,
    send: function (to, text) { return call("POST", "/api/v1/messages", { to: to, text: text }); },
    conversations: function () { return call("GET", "/api/v1/conversations"); },
    messages: function (number, limit, after) { return call("GET", messagesPath(number, limit, after)); },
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
