// Shared helpers. No innerHTML anywhere: all remote text goes through textContent.
(function () {
  "use strict";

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

  var PUBLIC = { login: 1, setup: 1, signup: 1 };
  var layer = window.SGApiLayer.create({
    fetch: function (u, o) { return window.fetch(u, o); },
    redirect: function (u) { window.location.href = u; },
    isPublicPage: function () { return !!PUBLIC[document.body.dataset.page]; }
  });
  function api(method, path, body) {
    return layer.api(method, path, body).then(function (res) {
      if (res.status === 0) { flash("Network error: could not reach the server."); }
      return res;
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

  // Poll fn every ms; paused while the tab is hidden. Returns stop(), which removes timer and listener.
  function poll(fn, ms) {
    var timer = null, stopped = false;
    function tick() { if (!document.hidden) { fn(); } }
    function start() { if (timer === null && !stopped) { timer = setInterval(tick, ms); } }
    function halt() { if (timer !== null) { clearInterval(timer); timer = null; } }
    function onVis() { if (document.hidden) { halt(); } else { tick(); start(); } }
    document.addEventListener("visibilitychange", onVis);
    if (!document.hidden) { start(); }
    return function stop() {
      stopped = true; halt();
      document.removeEventListener("visibilitychange", onVis);
    };
  }

  // Secrets shown once: "Done" wipes them from the page.
  function wireSecret() {
    var done = document.getElementById("done-secret");
    if (!done) { return; }
    done.addEventListener("click", function () {
      document.getElementById("secret").textContent = "";
      document.getElementById("secret-box").hidden = true;
      var c = document.getElementById("copy-secret"); if (c) { c.textContent = "Copy"; }
    });
  }
  wireSecret();

  function copyText(text, btn) {
    var done = function () { if (btn) { btn.textContent = "Copied"; } };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { flash("Copy failed: select and copy manually."); });
    } else { flash("Clipboard unavailable: select and copy manually."); }
  }

  // Push-not-configured banner: dismissible for this browser session only.
  (function banner() {
    var b = document.getElementById("push-banner"), x = document.getElementById("push-banner-dismiss");
    if (!b || !x) { return; }
    var KEY = "smsgw.pushBannerDismissed";
    try { if (window.sessionStorage.getItem(KEY) === "1") { b.hidden = true; } } catch (e) { /* storage blocked */ }
    x.addEventListener("click", function () {
      b.hidden = true;
      try { window.sessionStorage.setItem(KEY, "1"); } catch (e) { /* storage blocked */ }
    });
  })();

  var logout = document.getElementById("logout");
  if (logout) {
    logout.addEventListener("click", function () {
      api("POST", "/api/v1/auth/logout", {}).then(function () { window.location.href = "/login"; });
    });
  }

  window.SG = { el: el, clear: clear, api: api, flash: flash, errorText: errorText, fmtTime: fmtTime,
                poll: poll, copyText: copyText, wireSecret: wireSecret, clean: window.smsgwSanitize };
})();
