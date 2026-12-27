// Icon-button logic (Task 33), DOM-free so it runs under node (tests/web/js/icons.test.js) and in the browser
// (window.SGIcons). app.js builds the real elements from these specs (SG.icon / SG.iconButton / SG.setBusy); the server-side
// twin is the icon_button macro in templates/_macros.html. The glyphs live in templates/_icons.html (one inline SVG sprite);
// ICON_NAMES must list exactly those symbols (a pytest compares them).
(function (root) {
  "use strict";

  var ICON_NAMES = ["check", "x", "refresh", "trash", "copy", "upload", "download", "eye", "edit", "plus", "key", "send",
    "arrow-left", "arrow-right", "play", "unlink", "ban", "user-check", "user-x", "user-plus", "mail", "qr", "log-out", "log-in",
    "settings", "shield", "sun", "moon", "monitor", "external-link", "search", "filter", "info", "warning", "spinner", "google",
    "save", "list", "chevron-left", "chevron-right", "lock", "shield-off", "pause", "zap", "activity", "unlock", "star", "eye-off",
    "circle-check", "circle-x", "circle-dashed", "message", "phone", "link", "users", "menu", "help", "chevron-up", "more",
    "paperclip", "file", "user"];
  var KINDS = ["default", "primary", "danger", "danger-solid", "subtle"];

  function hasIcon(name) { return ICON_NAMES.indexOf(name) >= 0; }
  function href(name) {
    if (!hasIcon(name)) { throw new Error("unknown icon: " + name); }
    return "#i-" + name;
  }

  // Everything an icon-only control needs: a specific accessible name (aria-label), the same text as the native tooltip
  // (title) and as the CSS tooltip (data-tip, shown on hover and :focus-visible). `text` is for the few allow-listed buttons
  // that keep a visible word next to the icon; the accessible name still comes from `label`.
  function buttonSpec(o) {
    o = o || {};
    var label = typeof o.label === "string" ? o.label.trim() : "";
    if (!label) { throw new Error("icon button needs a label (its accessible name)"); }
    if (!o.icon) { throw new Error("icon button needs an icon"); }
    href(o.icon);
    var kind = o.kind || "default";
    if (KINDS.indexOf(kind) < 0) { throw new Error("unknown kind: " + kind); }
    var text = typeof o.text === "string" ? o.text : "";
    var attrs = { "aria-label": label, title: label, "data-tip": label };
    var tag = o.href ? "a" : "button";
    if (tag === "a") { attrs.href = o.href; } else { attrs.type = o.type || "button"; }
    if (o.id) { attrs.id = o.id; }
    var extra = o.attrs || {};
    Object.keys(extra).forEach(function (k) { attrs[k] = extra[k]; });
    var cls = ["icon-btn", "kind-" + kind];
    if (text) { cls.push("has-text"); }
    if (o.cls) { cls.push(o.cls); }
    return { tag: tag, attrs: attrs, className: cls.join(" "), icon: o.icon, text: text };
  }

  // Busy state: the icon turns into the spinner and aria-busy is set; the words go to the page's aria-live status region.
  function busySpec(busy, restoreIcon, message) {
    return busy ? { icon: "spinner", ariaBusy: "true", disabled: true, announce: message || "" }
                : { icon: restoreIcon, ariaBusy: null, disabled: false, announce: "" };
  }

  // Where the tooltip bubble goes (Task 35). The bubble is ONE element in <body> with position: fixed, so no scrolling table
  // wrapper (.scroll{overflow-x:auto}) can clip it; it only has to stay inside the viewport `vp` {w,h}. r = the button's
  // rect, tip = the bubble's size. Above the button when it fits, else below, else beside it (a tiny viewport); horizontally
  // centred, clamped to the viewport edges. Returns the bubble's top-left in viewport coordinates and the side it chose.
  function tipPosition(r, tip, vp) {
    var gap = 6, m = 8, cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2;
    function clamp(v, lo, hi) { return Math.max(lo, Math.min(v, Math.max(lo, hi))); }
    if (r.top - m >= tip.h + gap) { return { side: "above", left: clamp(cx - tip.w / 2, m, vp.w - tip.w - m), top: r.top - gap - tip.h }; }
    if (vp.h - r.bottom - m >= tip.h + gap) { return { side: "below", left: clamp(cx - tip.w / 2, m, vp.w - tip.w - m), top: r.bottom + gap }; }
    var top = clamp(cy - tip.h / 2, 0, vp.h - tip.h);
    if (vp.w - r.right - m >= tip.w + gap) { return { side: "right", left: r.right + gap, top: top }; }
    return { side: "left", left: Math.max(0, r.left - gap - tip.w), top: top };
  }

  // Tooltip visibility as a pure state machine (Task 38), so node can test it. State: {target, hover, kb, dismissed, pending,
  // visible}. `target` is whatever the DOM glue passes (an element or a test token); `hover` = the pointer is on the button or on the
  // bubble; `kb` = keyboard focus (:focus-visible) is on it; `dismissed` = Escape / activation closed it until the pointer or focus
  // leaves; `pending` = the pointer left and a short grace timer (TIP_GRACE_MS, bridging the gap to the bubble: WCAG 1.4.13
  // hoverable) will hide it unless the pointer arrives first. Events: enter{node} (node omitted = the bubble itself), leave, timer,
  // focus{node, visible}, blur, click, escape, gone.
  var TIP_GRACE_MS = 150;
  function tipInit() { return { target: null, hover: false, kb: false, dismissed: null, pending: false, visible: false }; }
  function tipReduce(st, ev) {
    var n = { target: st.target, hover: st.hover, kb: st.kb, dismissed: st.dismissed, pending: st.pending, visible: st.visible };
    switch (ev.type) {
      case "enter": if (ev.node !== undefined) { n.target = ev.node; } n.hover = n.target !== null; n.pending = false; break;
      case "leave": n.hover = false; n.dismissed = null; n.pending = st.visible && !st.kb; break;
      case "timer": if (st.pending && !st.hover) { n.pending = false; if (!n.kb) { n.target = null; n.dismissed = null; } } break;
      case "focus": if (ev.visible) { n.target = ev.node; n.kb = true; } else { n.kb = false; } break;
      case "blur": n.kb = false; if (!st.hover) { n.target = null; } n.dismissed = null; break;
      case "click": n.dismissed = n.target; n.kb = false; n.hover = false; n.pending = false; n.target = null; break;
      case "escape": n.dismissed = n.target; n.target = null; n.hover = false; n.kb = false; n.pending = false; break;
      case "gone": n = tipInit(); break;
      default: break;
    }
    if (n.target !== null && n.target === n.dismissed) { n.target = null; }     // a dismissed trigger stays quiet
    n.visible = n.target !== null && (n.hover || n.kb || n.pending);
    return n;
  }

  // Task 39: a trigger re-rendered by a live update or a poll (devices.js, the admin tables) is removed from the page without
  // any pointer, focus or scroll event. The DOM glue asks this on every DOM mutation: true when the bubble's trigger, the
  // trigger of a pending grace timer, or the remembered dismissed trigger is an element that is no longer in the document
  // (then it sends "gone", so nothing keeps showing for, or holding on to, a detached node).
  function tipDetached(st) {
    function dead(x) { return !!x && x.isConnected === false; }
    return !!st && (dead(st.target) || dead(st.dismissed));
  }

  var api = { ICON_NAMES: ICON_NAMES, KINDS: KINDS, hasIcon: hasIcon, href: href, buttonSpec: buttonSpec, busySpec: busySpec,
              tipPosition: tipPosition, tipInit: tipInit, tipReduce: tipReduce, tipDetached: tipDetached,
              TIP_GRACE_MS: TIP_GRACE_MS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGIcons = api; }
})(this);
