// Shared helpers. No innerHTML anywhere: all remote text goes through textContent.
(function () {
  "use strict";
  var csrfToken = null;

  function el(tag, attrs) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (k === "class") { n.className = v; }
      else if (k === "text") { n.textContent = v; }
      else if (k.indexOf("on") === 0 && typeof v === "function") { n.addEventListener(k.slice(2), v); }
      else if (v !== false && v !== null && v !== undefined) { n.setAttribute(k, v === true ? "" : v); }
    });
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c === null || c === undefined || c === false) { continue; }
      n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return n;
  }

  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } return node; }

  function getCsrf(force) {
    if (csrfToken && !force) { return Promise.resolve(csrfToken); }
    return fetch("/api/v1/auth/csrf", { credentials: "same-origin" }).then(function (r) {
      if (r.status === 401) { throw new Error("unauthenticated"); }
      return r.json();
    }).then(function (j) { csrfToken = j.csrf_token; return csrfToken; });
  }

  // api(method, path, body) -> {status, ok, data}; redirects to /login on 401 for page calls.
  function api(method, path, body, retried) {
    var write = method !== "GET" && method !== "HEAD";
    var pre = write ? getCsrf(false) : Promise.resolve(null);
    return pre.then(function (tok) {
      var headers = {};
      if (body !== undefined) { headers["Content-Type"] = "application/json"; }
      if (tok) { headers["X-CSRF-Token"] = tok; }
      return fetch(path, { method: method, headers: headers, credentials: "same-origin",
                           body: body === undefined ? undefined : JSON.stringify(body) });
    }).then(function (r) {
      return r.text().then(function (t) {
        var data = null;
        try { data = t ? JSON.parse(t) : null; } catch (e) { data = null; }
        if (r.status === 401 && document.body.dataset.page !== "login") { window.location.href = "/login"; }
        if (r.status === 403 && write && !retried && data && /CSRF/i.test(data.error || "")) {
          csrfToken = null;
          return getCsrf(true).then(function () { return api(method, path, body, true); });
        }
        return { status: r.status, ok: r.ok, data: data };
      });
    });
  }

  function flash(msg, kind) {
    var box = document.getElementById("flash");
    if (!box) { return; }
    clear(box);
    if (msg) { box.appendChild(el("p", { class: "flash " + (kind || "error"), text: msg })); }
  }

  function errorText(res) {
    var d = res && res.data;
    if (!d) { return "Request failed (" + (res ? res.status : "network") + ")"; }
    var s = d.error || "error";
    return d.detail ? s + ": " + d.detail : s;
  }

  function fmtTime(ts, isMs) {
    if (!ts) { return "never"; }
    return new Date(isMs ? ts : ts * 1000).toLocaleString();
  }

  // Poll fn every ms; paused while the tab is hidden; runs once immediately on becoming visible.
  function poll(fn, ms) {
    var timer = null;
    function tick() { if (!document.hidden) { fn(); } }
    function start() { if (timer === null) { timer = setInterval(tick, ms); } }
    function stop() { if (timer !== null) { clearInterval(timer); timer = null; } }
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) { stop(); } else { tick(); start(); } });
    if (!document.hidden) { start(); }
  }

  function copyText(text, btn) {
    var done = function () { if (btn) { btn.textContent = "Copied"; } };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { flash("Copy failed: select and copy manually."); });
    } else { flash("Clipboard unavailable: select and copy manually."); }
  }

  var logout = document.getElementById("logout");
  if (logout) {
    logout.addEventListener("click", function () {
      api("POST", "/api/v1/auth/logout", {}).then(function () { window.location.href = "/login"; });
    });
  }

  window.SG = { el: el, clear: clear, api: api, flash: flash, errorText: errorText, fmtTime: fmtTime,
                poll: poll, copyText: copyText, clean: window.smsgwSanitize };
})();
