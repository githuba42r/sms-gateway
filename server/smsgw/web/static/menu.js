// Context menu (Task 56), DOM glue over menumodel.js (the keys, the placement and the long-press timing are decided and node-tested
// there). One menu at a time, role=menu / menuitem (menu items are list items, not buttons: they carry visible words, the allowed
// exception for menus). Opens on right-click, ContextMenu / Shift+F10 on a focused row, touch long-press (500 ms), or an explicit
// call (the visible "more" icon button of a row). Arrow keys / Home / End / type-ahead move, Enter or Space chooses, Escape or a press
// outside closes (Escape inside a submenu goes back one level) and focus returns to where the menu came from. A submenu replaces
// the menu's items in place with a Back item first: that works at 375 px where a side flyout would not fit.
(function () {
  "use strict";
  var SG = window.SG, M = window.SGMenuModel, P = window.SGPop, doc = document;
  var cur = null;            // { ul, stack: [{items, label}], onSelect, anchor, restore, pt, alignEnd, opened }
  var BACK = { id: "__back", label: "Back", icon: "arrow-left" };

  function vp() { return { w: doc.documentElement.clientWidth || window.innerWidth, h: window.innerHeight }; }
  function items(c) { return c.stack[c.stack.length - 1].items; }
  function lis(c) { return Array.prototype.slice.call(c.ul.children); }

  function draw(c) {
    var level = c.stack[c.stack.length - 1], list = level.items;
    SG.clear(c.ul);
    c.ul.setAttribute("aria-label", level.label || "Actions");
    list.forEach(function (it, i) {
      if (it.separator) { c.ul.appendChild(SG.el("li", { class: "ctx-sep", role: "separator" })); return; }
      var li = SG.el("li", { class: "ctx-item" + (it.danger ? " danger" : ""), role: "menuitem", tabindex: "-1", "data-id": it.id,
                             "aria-disabled": it.disabled ? "true" : false, "aria-haspopup": it.submenu ? "menu" : false });
      if (it.icon) { li.appendChild(SG.icon(it.icon)); }
      li.appendChild(SG.el("span", { class: "ctx-label", text: it.label }));
      if (it.submenu) { li.appendChild(SG.icon("chevron-right", "ctx-more")); }
      li.addEventListener("click", function (ev) { ev.stopPropagation(); choose(c, i, ev); });
      li.addEventListener("mouseenter", function () { if (!it.disabled) { li.focus(); } });
      c.ul.appendChild(li);
    });
    layout(c);
  }

  function layout(c) {
    var s = c.ul.style;
    s.left = "0px"; s.top = "0px"; s.maxHeight = ""; s.visibility = "hidden";
    var r = c.ul.getBoundingClientRect();
    var p = M.place(c.pt, { w: r.width, h: r.height }, vp(), { alignEnd: c.alignEnd, gap: c.gap || 0, height: c.height || 0 });
    s.left = p.left + "px"; s.top = p.top + "px"; s.maxHeight = p.maxHeight + "px"; s.visibility = "";
  }

  function focusAt(c, i) { var li = lis(c)[i]; if (li) { li.focus({ preventScroll: true }); } }

  // ev: the click that chose the item (absent for the keyboard). The anchor {x, y, rect, via} tells a confirm where the choice was made.
  function choose(c, i, ev) {
    var a = M.activate(items(c), i);
    if (a.type === "submenu") {
      c.stack.push({ items: [BACK, { separator: true }].concat(a.items), label: a.item.label });
      draw(c);
      focusAt(c, M.firstUsable(items(c)));
    } else if (a.type === "select") {
      if (a.item.id === BACK.id) { back(c); return; }
      if (c.touchOpen && Date.now() - c.opened < 350) { return; }       // the finger that long-pressed is still lifting
      var done = c.onSelect, li = lis(c)[i], pointed = !!ev && ev.detail > 0;
      var anchor = P.anchorFrom({ x: pointed ? ev.clientX : undefined, y: pointed ? ev.clientY : undefined, via: pointed ? (c.touchOpen ? "touch" : "pointer") : "key",
                                  rect: li ? li.getBoundingClientRect() : null });
      close(true);
      if (done) { done(a.item, anchor); }
    }
  }

  function back(c) {
    c.stack.pop();
    draw(c);
    focusAt(c, 0);
  }

  function onKey(ev) {
    if (!cur) { return; }
    var c = cur, k = ev.key, list = items(c), li = lis(c), idx = li.indexOf(doc.activeElement);
    if (k === "Escape") { ev.preventDefault(); ev.stopPropagation(); if (c.stack.length > 1) { back(c); } else { close(true); } return; }
    if (k === "Tab") { close(false); return; }
    if (k === "ArrowDown" || k === "ArrowUp" || k === "Home" || k === "End") {
      ev.preventDefault();
      var n = M.move(list, idx, k);
      if (n >= 0) { focusAt(c, n); }
    } else if (k === "ArrowRight") {
      if (list[idx] && list[idx].submenu) { ev.preventDefault(); choose(c, idx); }
    } else if (k === "ArrowLeft") {
      if (c.stack.length > 1) { ev.preventDefault(); back(c); }
    } else if (k === "Enter" || k === " ") {
      ev.preventDefault();
      if (idx >= 0) { choose(c, idx); }
    } else if (k.length === 1 && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
      var t = M.byLetter(list, idx, k);
      if (t >= 0) { focusAt(c, t); }
    }
  }

  var shut = { el: null, t: 0 };         // the press that dismissed the menu, so the same button's click does not reopen it
  function onOutside(ev) {
    if (cur && !cur.ul.contains(ev.target)) { shut = { el: ev.target.closest ? ev.target.closest(".icon-btn") : null, t: Date.now() }; close(false); }
  }
  function onDismiss(ev) { if (cur && !(ev && ev.target && cur.ul.contains(ev.target))) { close(false); } }

  // o: { items, onSelect(item), x, y (viewport px), alignEnd, anchor (element), restore() -> element to refocus, via: "key" | "pointer"
  //      | "touch", label }
  function open(o) {
    if (cur && cur.anchor === o.anchor) { return; }          // the keydown and its follow-up contextmenu event open it once
    close(false);
    var ul = SG.el("ul", { class: "ctx-menu", role: "menu", tabindex: "-1", id: "ctx-menu" });
    var c = cur = { ul: ul, stack: [{ items: o.items, label: o.label }], onSelect: o.onSelect, anchor: o.anchor, restore: o.restore,
                    pt: { x: o.x, y: o.y }, alignEnd: !!o.alignEnd, gap: o.gap || 0, height: o.height || 0,
                    opened: Date.now(), touchOpen: o.via === "touch" };
    doc.body.appendChild(ul);
    ul.addEventListener("keydown", onKey);
    doc.addEventListener("pointerdown", onOutside, true);
    window.addEventListener("resize", onDismiss);
    window.addEventListener("scroll", onDismiss, true);
    window.addEventListener("blur", onDismiss);
    draw(c);
    if (o.via === "key") { focusAt(c, M.firstUsable(o.items)); } else { ul.focus({ preventScroll: true }); }
    if (o.anchor && o.anchor.setAttribute && o.anchor.getAttribute("aria-haspopup")) { o.anchor.setAttribute("aria-expanded", "true"); }
  }

  function close(refocus) {
    var c = cur;
    if (!c) { return; }
    cur = null;
    doc.removeEventListener("pointerdown", onOutside, true);
    window.removeEventListener("resize", onDismiss);
    window.removeEventListener("scroll", onDismiss, true);
    window.removeEventListener("blur", onDismiss);
    if (c.ul.parentNode) { c.ul.parentNode.removeChild(c.ul); }
    if (c.anchor && c.anchor.setAttribute && c.anchor.getAttribute("aria-haspopup")) { c.anchor.setAttribute("aria-expanded", "false"); }
    if (refocus) {
      var t = (c.restore && c.restore()) || c.anchor;
      if (t && doc.body.contains(t) && t.focus) { t.focus(); }
    }
  }

  // Wires a container whose rows (matched by `sel`) get a menu: resolve(row) -> {items, onSelect, restore?, label?} or null.
  function delegate(container, sel, resolve) {
    var lp = M.longPress({ set: function (f, ms) { return window.setTimeout(f, ms); }, clear: function (t) { window.clearTimeout(t); },
      fire: function (x, y) {
        if (lp.row) { show(lp.row, x, y, "touch"); }
        window.setTimeout(function () { lp.reset(); }, 800);       // when no click follows the press, do not swallow an unrelated later one
      } });
    function rowOf(t) { return t && t.closest ? t.closest(sel) : null; }
    function show(row, x, y, via) {
      var spec = resolve(row);
      if (!spec) { return; }
      open({ items: spec.items, onSelect: spec.onSelect, restore: spec.restore, label: spec.label, anchor: row, x: x, y: y, via: via });
    }
    container.addEventListener("contextmenu", function (ev) {
      var row = rowOf(ev.target);
      if (!row || !resolve(row)) { return; }
      ev.preventDefault();
      show(row, ev.clientX, ev.clientY, "pointer");
    });
    container.addEventListener("keydown", function (ev) {
      if (!M.isOpenKey(ev)) { return; }
      var row = rowOf(ev.target);
      if (!row || !resolve(row)) { return; }
      ev.preventDefault();
      var r = row.getBoundingClientRect();
      show(row, Math.max(r.left + 16, 8), r.top + Math.min(r.height, 44), "key");
    });
    container.addEventListener("pointerdown", function (ev) {
      lp.reset();
      if (ev.pointerType === "mouse" || ev.button > 0) { return; }
      var row = rowOf(ev.target);
      if (!row || (ev.target.closest && ev.target.closest(".icon-btn"))) { return; }
      lp.row = row; lp.reset(); lp.start(ev.clientX, ev.clientY);
    });
    container.addEventListener("pointermove", function (ev) { lp.move(ev.clientX, ev.clientY); });
    ["pointerup", "pointercancel"].forEach(function (t) { container.addEventListener(t, function () { lp.end(); }); });
    container.addEventListener("click", function (ev) {       // the click that ends a long press must not follow the row's link
      if (lp.fired()) { lp.reset(); ev.preventDefault(); ev.stopPropagation(); }
    }, true);
  }

  // The visible "more" icon button of a row: opens the same menu below it, aligned to its right edge.
  function openFromButton(btn, spec, ev) {
    if (shut.el === btn && Date.now() - shut.t < 400) { shut = { el: null, t: 0 }; return; }      // this press just closed its own menu
    var r = btn.getBoundingClientRect();
    open({ items: spec.items, onSelect: spec.onSelect, restore: spec.restore || function () { return btn; }, label: spec.label,
           anchor: btn, x: r.right, y: r.bottom, alignEnd: true, gap: 4, height: r.height + 8,
           via: ev && ev.detail === 0 ? "key" : "pointer" });
  }

  window.SGMenu = { open: open, close: close, delegate: delegate, openFromButton: openFromButton, isOpen: function () { return !!cur; } };
})();
