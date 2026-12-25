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
      else if (/^on/i.test(k)) { /* skipped */ }          // never an inline handler attribute from a string (the CSP would block it anyway)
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
  // `message` (what is happening, e.g. "Confirming your email address") is written to the page's aria-live region #sg-live.
  function announce(msg) { var r = document.getElementById("sg-live"); if (r) { r.textContent = msg || ""; } }
  function setBusy(btn, busy, message) {
    var use = btn.querySelector("use");
    if (!use) { return; }
    announce(I.busySpec(busy, "", message).announce);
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
    refreshTip(btn);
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

  // Tooltip (Task 35): ONE bubble element in <body> (position: fixed, so a scrolling .scroll table wrapper cannot clip it), filled
  // from the trigger's data-tip and placed by the DOM-free I.tipPosition so it stays inside the viewport. Shown on hover and on
  // keyboard focus (:focus-visible), hidden on pointer/focus leave and Escape, repositioned on scroll and resize (WCAG 1.4.13: dismissible,
  // hoverable, persistent). Positions are set through the CSSOM (element.style.left/top), which a strict style-src allows.
  // Visibility is the pure state machine I.tipReduce (tested in node): hover or keyboard focus shows, a short grace timer bridges the
  // gap between button and bubble so the pointer can reach it, click / Escape dismiss it, and a re-rendered (disconnected) trigger
  // removes it. A mouse click leaves focus on the button but that is not :focus-visible, so it never pins the bubble.
  var tipEl = null, tipFor = null, tipSt = I.tipInit(), tipTimer = null;
  function tipNode() {
    if (!tipEl) {
      tipEl = el("div", { class: "sg-tip", id: "sg-tip", "aria-hidden": "true", hidden: true });
      tipEl.addEventListener("pointerenter", function () { tipSend({ type: "enter" }); });
      tipEl.addEventListener("pointerleave", function () { tipSend({ type: "leave" }); });
      document.body.appendChild(tipEl);
    }
    return tipEl;
  }
  function hideTip() { if (tipEl) { tipEl.hidden = true; } tipFor = null; }
  function tipSend(ev) {
    tipSt = I.tipReduce(tipSt, ev);
    if (tipTimer) { clearTimeout(tipTimer); tipTimer = null; }
    if (tipSt.pending) { tipTimer = setTimeout(function () { tipTimer = null; tipSend({ type: "timer" }); }, I.TIP_GRACE_MS); }
    if (tipSt.visible && tipSt.target) { showTip(tipSt.target); } else { hideTip(); }
  }
  function showTip(btn) {
    if (!btn.isConnected) { hideTip(); return; }
    var text = btn.getAttribute("data-tip");
    // a visible word needs no bubble (Task 46: the main-nav words are clipped on wide screens, so those links DO get one there)
    var word = btn.classList.contains("has-text") ? btn.querySelector(".btn-text") : null;
    if (!text || (word && word.offsetWidth > 2)) { hideTip(); return; }
    var t = tipNode();
    t.textContent = text; t.hidden = false; tipFor = btn;
    t.style.left = "0px"; t.style.top = "0px";
    var r = btn.getBoundingClientRect(), w = t.offsetWidth, h = t.offsetHeight;
    var p = I.tipPosition(r, { w: w, h: h }, { w: document.documentElement.clientWidth, h: document.documentElement.clientHeight });
    t.style.left = Math.round(p.left) + "px"; t.style.top = Math.round(p.top) + "px";
    t.setAttribute("data-side", p.side);
  }
  function tipTarget(e) { return e.target && e.target.closest ? e.target.closest(".icon-btn") : null; }
  function focusVisible(n) { try { return n.matches(":focus-visible"); } catch (x) { return true; } }
  document.addEventListener("pointerover", function (e) { var b = tipTarget(e); if (b && e.pointerType !== "touch") { tipSend({ type: "enter", node: b }); } });
  document.addEventListener("pointerout", function (e) {
    var b = tipTarget(e); if (!b) { return; }
    var to = e.relatedTarget;
    if (to && to.closest && to.closest(".icon-btn") === b) { return; }              // moved between the button's own children
    tipSend({ type: "leave" });
  });
  document.addEventListener("focusin", function (e) { var b = tipTarget(e); if (b) { tipSend({ type: "focus", node: b, visible: focusVisible(b) }); } });
  document.addEventListener("focusout", function (e) { if (tipTarget(e)) { tipSend({ type: "blur" }); } });
  document.addEventListener("click", function (e) { if (tipTarget(e)) { tipSend({ type: "click" }); } }, true);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && tipFor) { tipSend({ type: "escape" }); } });
  // scrolling (also the scroll a keyboard focus causes) and resizing move the trigger: follow it, hide when it left the screen
  // or was removed from the page (a re-rendered table)
  function followTip() {
    if (!tipFor) { return; }
    if (!tipFor.isConnected) { tipSend({ type: "gone" }); return; }
    var r = tipFor.getBoundingClientRect();
    if (r.bottom < 0 || r.top > document.documentElement.clientHeight || r.right < 0 || r.left > document.documentElement.clientWidth) { tipSend({ type: "gone" }); } else { showTip(tipFor); }
  }
  window.addEventListener("scroll", followTip, true);
  window.addEventListener("resize", followTip);
  // Task 39: live updates and polls re-render tables while the pointer rests on a button; no pointer/scroll event follows, so
  // watch the DOM itself: a removed trigger (or the trigger of a pending grace timer) takes its bubble with it at once.
  if (typeof MutationObserver === "function") {
    new MutationObserver(function () { if (I.tipDetached(tipSt)) { tipSend({ type: "gone" }); } })
      .observe(document.documentElement, { childList: true, subtree: true });
  }
  // The label of a button can change while its bubble is up (copy -> "Copied"): repaint it.
  function refreshTip(btn) { if (tipFor === btn) { if (!btn.isConnected) { tipSend({ type: "gone" }); } else { showTip(btn); } } }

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

  // Background polls (Task 50: the pairing status): the same layer without the "Network error" flash on every failed try.
  function quietApi(method, path, body) { return layer.api(method, path, body); }

  // ---- Task 63: green confirmation messages. Each one stays SG.toast duration (15 s), fades out (0.4 s, none with reduced motion)
  // and goes; an icon-only close button removes it at once. Hover or keyboard focus inside it holds the timer (it restarts in full
  // afterwards). The timing lives in toastmodel.js (node-tested). Errors, warnings and flow messages the user must read are not
  // attached. node: the message element; o.onGone(): what "removed" means (flash: take it out of the layout; a fixed aria-live
  // status element: empty it, it must stay in the DOM).
  function toastAttach(node, o) {
    o = o || {};
    if (node._toast) { node._toast.cancel(); }
    var T = window.SGToast, mq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
    var ctl = T.create({
      duration: o.duration,
      setTimeout: function (f, ms) { return window.setTimeout(f, ms); },
      clearTimeout: function (t) { window.clearTimeout(t); },
      reducedMotion: function () { return !!(mq && mq.matches); },
      onFade: function () { node.classList.add("toast-leaving"); },
      onRevive: function () { node.classList.remove("toast-leaving"); },
      onGone: function () { node._toast = null; node.classList.remove("toast-leaving"); if (o.onGone) { o.onGone(node); } }
    });
    node._toast = ctl;
    node.classList.add("toast");
    // The button has no text, only an aria-label, so the live region announces the message once and closing says nothing.
    node.appendChild(iconButton({ icon: "x", label: "Dismiss message", kind: "subtle", cls: "toast-close", onclick: function () { ctl.dismiss(); } }));
    node.addEventListener("mouseenter", function () { ctl.hold("hover", true); });
    node.addEventListener("mouseleave", function () { ctl.hold("hover", false); });
    node.addEventListener("focusin", function () { ctl.hold("focus", true); });
    node.addEventListener("focusout", function () { ctl.hold("focus", false); });
    ctl.start();
    return ctl;
  }
  // A fixed status element (a note span that stays in the page): replace its content with `text` + the close button, or empty it.
  // o.onGone() runs when the message went away by itself or by the button (so a caller's own copy of the text can be dropped).
  function toastShow(elm, text, o) {
    o = o || {};
    if (elm._toast) { elm._toast.cancel(); elm._toast = null; }
    elm.classList.remove("toast", "toast-leaving");
    clear(elm);
    if (!text) { return; }
    elm.appendChild(document.createTextNode(text));
    toastAttach(elm, { duration: o.duration, onGone: function () { clear(elm); if (o.onGone) { o.onGone(); } } });
  }
  var toast = { attach: toastAttach, show: toastShow,
    setDuration: function (ms) { window.SGToast.setDuration(ms); }, duration: function () { return window.SGToast.getDuration(); } };

  function flash(msg, kind) {
    var box = document.getElementById("flash");
    if (!box) { return; }
    if (box._toastNode && box._toastNode._toast) { box._toastNode._toast.cancel(); }   // the older message's timer must not touch the newer one
    box._toastNode = null;
    clear(box);
    if (!msg) { return; }
    var p = el("p", { class: "flash " + (kind || "error") });
    p.appendChild(el("span", { class: "flash-text", text: msg }));
    box.appendChild(p);
    if (kind === "ok") {
      box._toastNode = p;
      toastAttach(p, { onGone: function (n) { if (n.parentNode) { n.parentNode.removeChild(n); } } });
    }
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

  window.SG = { announce: announce, icon: icon, iconButton: iconButton, tabButton: tabButton, setBusy: setBusy, flashIcon: flashIcon, resetIcon: resetIcon, setIcon: setIcon, el: el, clear: clear, api: api, flash: flash, toast: toast, errorText: errorText, fmtTime: fmtTime,
                poll: poll, quietApi: quietApi, copyText: copyText, wireSecret: wireSecret, clean: window.smsgwSanitize };
})();
