// DOM-free placement of the delete confirm popover (Task 60; tests/web/js/popmodel.test.js). The confirm opens where the user acted:
// at the pointer for a menu choice or a drop, beside the focused row / menu item for a keyboard choice, at the touch point for a touch.
// At <= 600 px wide it is a bottom sheet instead. conversations.js draws it.
(function (root) {
  "use strict";

  var SHEET_MAX = 600;       // viewport widths up to this get the bottom sheet
  var MARGIN = 8;            // px kept free at every viewport edge
  var NEAR = 14;             // px the pointer sits inside the popover's top-left corner (or bottom-right when it flips)
  var GAP = 6;               // px between a keyboard anchor's rect and the popover

  function isSheet(vp) { return vp.w <= SHEET_MAX; }

  // An anchor {x, y, rect?, via} from the pieces of an event: `via` is "pointer" | "touch" | "key". A keyboard activation (or a click
  // with detail 0) has no meaningful pointer, so it keeps the rect of the focused element.
  function anchorFrom(o) {
    o = o || {};
    var via = o.via === "key" || o.via === "touch" ? o.via : "pointer";
    var rect = o.rect ? { left: o.rect.left, top: o.rect.top, right: o.rect.right, bottom: o.rect.bottom } : null;
    var x = typeof o.x === "number" ? o.x : (rect ? rect.left : 0), y = typeof o.y === "number" ? o.y : (rect ? rect.bottom : 0);
    return { x: x, y: y, rect: rect, via: typeof o.x === "number" ? via : "key" };
  }

  // Where a popover of `size` {w,h} goes for `anchor` inside viewport `vp` {w,h}: {mode:"sheet"} or
  // {mode:"pop", left, top, width, maxHeight}. Always fully inside the viewport (a taller one gets maxHeight and scrolls).
  function place(anchor, size, vp) {
    if (isSheet(vp)) { return { mode: "sheet" }; }
    var a = anchor || anchorFrom({}), m = MARGIN;
    var w = Math.min(size.w, Math.max(0, vp.w - 2 * m)), maxH = Math.max(0, vp.h - 2 * m), h = Math.min(size.h, maxH);
    var left, top;
    if (a.via === "key" && a.rect) {            // below the focused element, else above it; left edges aligned
      left = a.rect.left;
      top = a.rect.bottom + GAP + h <= vp.h - m ? a.rect.bottom + GAP : a.rect.top - GAP - h;
    } else {                                    // the pointer is just inside a corner; flip left / above when that corner would overflow
      left = a.x + w - NEAR > vp.w - m ? a.x - w + NEAR : a.x - NEAR;
      top = a.y + h - NEAR > vp.h - m ? a.y - h + NEAR : a.y - NEAR;
    }
    left = Math.max(m, Math.min(left, vp.w - w - m));
    top = Math.max(m, Math.min(top, vp.h - h - m));
    return { mode: "pop", left: Math.round(left), top: Math.round(top), width: Math.round(w), maxHeight: Math.round(maxH) };
  }

  var api = { SHEET_MAX: SHEET_MAX, MARGIN: MARGIN, NEAR: NEAR, isSheet: isSheet, anchorFrom: anchorFrom, place: place };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGPop = api; }
})(this);
