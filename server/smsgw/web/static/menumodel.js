// DOM-free model of the context menu (Task 56; tests/web/js/menumodel.test.js): which key opens a menu, how arrow keys move
// through the items, where the menu is placed so it stays inside the viewport, and the touch long-press timing. menu.js draws it.
(function (root) {
  "use strict";

  var LONG_PRESS_MS = 500;      // a finger held this long on a row opens its menu
  var LONG_PRESS_SLOP = 10;     // px the finger may drift before it is a scroll, not a press
  var MARGIN = 8;               // px kept free at every viewport edge

  // ContextMenu key, or Shift+F10 (the two standard keyboard routes). Ctrl/Alt/Meta variants are other shortcuts.
  function isOpenKey(ev) {
    if (!ev) { return false; }
    if (ev.key === "ContextMenu" && !ev.ctrlKey && !ev.altKey && !ev.metaKey) { return true; }
    return ev.key === "F10" && !!ev.shiftKey && !ev.ctrlKey && !ev.altKey && !ev.metaKey;
  }

  function usable(items, i) { return !!items[i] && !items[i].disabled && !items[i].separator; }
  function firstUsable(items) { for (var i = 0; i < items.length; i++) { if (usable(items, i)) { return i; } } return -1; }
  function lastUsable(items) { for (var i = items.length - 1; i >= 0; i--) { if (usable(items, i)) { return i; } } return -1; }

  // The focused index after `key` (-1 = nothing focused yet). Disabled items and separators are skipped; Arrow keys wrap.
  function move(items, index, key) {
    var n = items.length, i;
    if (!n || firstUsable(items) < 0) { return -1; }
    if (key === "Home") { return firstUsable(items); }
    if (key === "End") { return lastUsable(items); }
    var step = key === "ArrowDown" ? 1 : key === "ArrowUp" ? -1 : 0;
    if (!step) { return index; }
    if (index < 0) { return step > 0 ? firstUsable(items) : lastUsable(items); }
    i = index;
    for (var k = 0; k < n; k++) {
      i = (i + step + n) % n;
      if (usable(items, i)) { return i; }
    }
    return index;
  }

  // Type-ahead: the next usable item (after `index`, wrapping) whose label starts with the typed letter; -1 when none.
  function byLetter(items, index, ch) {
    var c = String(ch || "").toLowerCase();
    if (c.length !== 1) { return -1; }
    for (var k = 1; k <= items.length; k++) {
      var i = (Math.max(index, -1) + k) % items.length;
      if (usable(items, i) && String(items[i].label || "").toLowerCase().charAt(0) === c) { return i; }
    }
    return -1;
  }

  // What choosing item `i` does: {type:"submenu", items} | {type:"select", item} | {type:"none"} (disabled, separator, out of range).
  function activate(items, i) {
    if (!usable(items, i)) { return { type: "none" }; }
    var it = items[i];
    if (it.submenu && it.submenu.length) { return { type: "submenu", item: it, items: it.submenu }; }
    return { type: "select", item: it };
  }

  // Position of a menu of `size` {w,h} opened at point {x,y} inside viewport {w,h}. Below the point when it fits, else above, else
  // clamped (with maxHeight so it scrolls). opts.alignEnd puts the menu's right edge at x (a button at the right of a row).
  function place(pt, size, vp, opts) {
    opts = opts || {};
    var m = opts.margin === undefined ? MARGIN : opts.margin;
    var w = Math.min(size.w, Math.max(0, vp.w - 2 * m)), maxH = Math.max(0, vp.h - 2 * m), h = Math.min(size.h, maxH);
    var left = opts.alignEnd ? pt.x - w : pt.x;
    left = Math.max(m, Math.min(left, vp.w - w - m));
    var gap = opts.gap || 0, top;
    if (pt.y + gap + h <= vp.h - m) { top = pt.y + gap; }
    else if (pt.y - (opts.height || 0) - h >= m) { top = pt.y - (opts.height || 0) - h; }
    else { top = Math.max(m, vp.h - h - m); }
    return { left: Math.round(left), top: Math.round(top), maxHeight: Math.round(maxH), width: Math.round(w) };
  }

  // Touch long-press. Deterministic: timers are injected. start(x,y) arms; move(x,y) disarms when the finger drifted more than the
  // slop (a scroll); end() disarms. fired() is true once the press fired (until reset), so the click that follows can be swallowed.
  function longPress(o) {
    var delay = o.delay || LONG_PRESS_MS, slop = o.slop === undefined ? LONG_PRESS_SLOP : o.slop;
    var timer = null, sx = 0, sy = 0, did = false;
    function cancel() { if (timer !== null) { o.clear(timer); timer = null; } }
    return {
      start: function (x, y) {
        cancel(); did = false; sx = x; sy = y;
        timer = o.set(function () { timer = null; did = true; o.fire(sx, sy); }, delay);
      },
      move: function (x, y) { if (timer !== null && Math.abs(x - sx) + Math.abs(y - sy) > slop) { cancel(); } },
      end: function () { cancel(); },
      armed: function () { return timer !== null; },
      fired: function () { return did; },
      reset: function () { did = false; }
    };
  }

  var api = { LONG_PRESS_MS: LONG_PRESS_MS, LONG_PRESS_SLOP: LONG_PRESS_SLOP, MARGIN: MARGIN, isOpenKey: isOpenKey, move: move,
              byLetter: byLetter, activate: activate, place: place, longPress: longPress, firstUsable: firstUsable };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGMenuModel = api; }
})(this);
