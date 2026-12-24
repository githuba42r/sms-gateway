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

  // ---- icon buttons (Task 33). The specs come from icons.js (DOM-free, node-tested); this is the only place in static/*.js that
  // creates a <button> (tests/web/test_icon_lint.py greps for it). Server-rendered buttons use the icon_button macro instead.
  var I = window.SGIcons, SVGNS = "http://www.w3.org/2000/svg";
  function icon(name, cls) {
    var svg = document.createElementNS(SVGNS, "svg"), use = document.createElementNS(SVGNS, "use");
    svg.setAttribute("class", "icon" + (cls ? " " + cls : ""));
    svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
    use.setAttribute("href", I.href(name));
    svg.appendChild(use);
    return svg;
  }
  // o: { icon, label (required: accessible name + tooltip), kind, id, type, text (allow-list only), href (makes it a link),
  //      attrs, cls, onclick }
  function iconButton(o) {
    var spec = I.buttonSpec(o), n = document.createElement(spec.tag);
    Object.keys(spec.attrs).forEach(function (k) { n.setAttribute(k, spec.attrs[k]); });
    n.className = spec.className;
    n.appendChild(icon(spec.icon));
    if (spec.text) { n.appendChild(el("span", { class: "btn-text", text: spec.text })); }
    if (typeof o.onclick === "function") { n.addEventListener("click", o.onclick); }
    return n;
  }
  // A tab (role=tab) is labelled by its visible words (nginx, Caddy, ...), so it is the one non-icon button; it is built here
  // so that no other script needs createElement("button").
  function tabButton(attrs, text) {
    var b = document.createElement("button");
    b.type = "button"; b.textContent = text;
    Object.keys(attrs || {}).forEach(function (k) { if (k === "class") { b.className = attrs[k]; } else { b.setAttribute(k, attrs[k]); } });
    return b;
  }
  // Busy state of an icon button: spinner icon + aria-busy (the words go to the page's aria-live status region).
  function setBusy(btn, busy) {
    var use = btn.querySelector("use");
    if (!use) { return; }
    if (busy) {
      if (btn.getAttribute("aria-busy") === "true") { return; }
      btn.setAttribute("data-icon-restore", use.getAttribute("href"));
      use.setAttribute("href", I.href("spinner")); btn.setAttribute("aria-busy", "true");
    } else {
      var back = btn.getAttribute("data-icon-restore");
      if (back) { use.setAttribute("href", back); }
      btn.removeAttribute("data-icon-restore"); btn.removeAttribute("aria-busy");
    }
  }
  // Swap the glyph of an icon button (e.g. copy -> check) and its accessible name together.
  function setIcon(btn, name, label) {
    var use = btn.querySelector("use");
    if (use) { use.setAttribute("href", I.href(name)); }
    if (label) { btn.setAttribute("aria-label", label); btn.setAttribute("title", label); btn.setAttribute("data-tip", label); }
  }

  // Show a result on the button for a moment (copy -> check), then restore its glyph and accessible name. The wording goes to
  // the aria-live region (#flash) via the caller, never into the button.
  function flashIcon(btn, name, label, ms) {
    var use = btn.querySelector("use");
    if (!use) { return; }
    if (!btn.hasAttribute("data-icon-orig")) {
      btn.setAttribute("data-icon-orig", use.getAttribute("href")); btn.setAttribute("data-label-orig", btn.getAttribute("aria-label"));
    }
    setIcon(btn, name, label);
    clearTimeout(btn._flashTimer);
    btn._flashTimer = setTimeout(function () { resetIcon(btn); }, ms || 2000);
  }
  function resetIcon(btn) {
    if (!btn.hasAttribute("data-icon-orig")) { return; }
    var use = btn.querySelector("use");
    if (use) { use.setAttribute("href", btn.getAttribute("data-icon-orig")); }
    var l = btn.getAttribute("data-label-orig");
    if (l) { btn.setAttribute("aria-label", l); btn.setAttribute("title", l); btn.setAttribute("data-tip", l); }
    btn.removeAttribute("data-icon-orig"); btn.removeAttribute("data-label-orig");
  }

  // Tooltip bubbles are pure CSS (.icon-btn::after); this only picks the side so a bubble never leaves the viewport (375 px)
  // or the scrolling table wrapper, and lets Escape dismiss it (WCAG 1.4.13).
  function placeTip(btn) {
    var r = btn.getBoundingClientRect(), box = btn.closest ? btn.closest(".scroll") : null;
    var bounds = box ? box.getBoundingClientRect() : { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
    var label = btn.getAttribute("data-tip") || "", w = Math.min(224, window.innerWidth - 32, label.length * 7 + 16);
    var lines = Math.max(1, Math.ceil((label.length * 7 + 16) / Math.max(w, 1)));
    var p = I.tipPlacement(r, bounds, { w: w, h: lines * 18 + 14 });
    btn.classList.toggle("tip-start", p.h === "start"); btn.classList.toggle("tip-end", p.h === "end");
    btn.classList.toggle("tip-below", p.v === "below");
  }
  function tipTarget(e) { return e.target && e.target.closest ? e.target.closest(".icon-btn") : null; }
  ["pointerover", "focusin"].forEach(function (t) {
    document.addEventListener(t, function (e) { var b = tipTarget(e); if (b) { placeTip(b); } });
  });
  ["pointerout", "focusout"].forEach(function (t) {
    document.addEventListener(t, function (e) { var b = tipTarget(e); if (b) { b.classList.remove("tip-off"); } });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") { return; }
    var b = document.activeElement && document.activeElement.classList && document.activeElement.classList.contains("icon-btn") ? document.activeElement : document.querySelector(".icon-btn:hover");
    if (b) { b.classList.add("tip-off"); }
  });

  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } return node; }

  var layer = window.SGApiLayer.create({
    fetch: function (u, o) { return window.fetch(u, o); },
    redirect: function (u) { window.location.href = u; },
    isPublicPage: function () { return window.SGApiLayer.isPublic(document.body.dataset.page); }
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
      var c = document.getElementById("copy-secret"); if (c) { resetIcon(c); }
    });
  }
  wireSecret();

  function copyText(text, btn) {
    var done = function () { flash("Copied to the clipboard.", "ok"); if (btn) { flashIcon(btn, "check", "Copied"); } };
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

  window.SG = { icon: icon, iconButton: iconButton, tabButton: tabButton, setBusy: setBusy, flashIcon: flashIcon, resetIcon: resetIcon, setIcon: setIcon, el: el, clear: clear, api: api, flash: flash, errorText: errorText, fmtTime: fmtTime,
                poll: poll, copyText: copyText, wireSecret: wireSecret, clean: window.smsgwSanitize };
})();
