// Icon-button logic (Task 33), DOM-free so it runs under node (tests/web/js/icons.test.js) and in the browser
// (window.SGIcons). app.js builds the real elements from these specs (SG.icon / SG.iconButton / SG.setBusy); the server-side
// twin is the icon_button macro in templates/_macros.html. The glyphs live in templates/_icons.html (one inline SVG sprite);
// ICON_NAMES must list exactly those symbols (a pytest compares them).
(function (root) {
  "use strict";

  var ICON_NAMES = ["check", "x", "refresh", "trash", "copy", "upload", "download", "eye", "edit", "plus", "key", "send",
    "arrow-left", "arrow-right", "play", "unlink", "ban", "user-check", "user-x", "user-plus", "mail", "qr", "log-out", "log-in",
    "settings", "shield", "sun", "moon", "monitor", "external-link", "search", "filter", "info", "warning", "spinner", "google",
    "save", "list", "chevron-left", "chevron-right", "lock"];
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
  function busySpec(busy, restoreIcon) {
    return busy ? { icon: "spinner", ariaBusy: "true", disabled: true } : { icon: restoreIcon, ariaBusy: null, disabled: false };
  }

  // Where a tooltip of size tip {w,h} goes for a button `r`, so it stays inside `bounds` (the viewport, or the scrolling
  // table wrapper that would clip it). Horizontal: centred when it fits, else start- or end-aligned to the button.
  function tipPlacement(r, bounds, tip) {
    var cx = (r.left + r.right) / 2, half = tip.w / 2, m = 8;
    var h = "center";
    if (cx - half < bounds.left + m) { h = "start"; } else if (cx + half > bounds.right - m) { h = "end"; }
    var v = r.top - bounds.top >= tip.h + m ? "above" : (bounds.bottom - r.bottom >= tip.h + m ? "below" : "above");
    return { h: h, v: v };
  }

  var api = { ICON_NAMES: ICON_NAMES, KINDS: KINDS, hasIcon: hasIcon, href: href, buttonSpec: buttonSpec, busySpec: busySpec,
              tipPlacement: tipPlacement };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGIcons = api; }
})(this);
