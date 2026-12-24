// Main-navigation hamburger (Task 46). On narrow screens (MEDIA = the 40rem / 640px mobile breakpoint of app.css) the nav links
// collapse into a panel opened by #nav-toggle. This is a DISCLOSURE, not a modal drawer: nothing behind the panel is inerted and
// there is no focus trap. The toggle comes first in the tab order, the panel's links follow it, and tabbing out of the panel
// closes it. Closes on: Escape (focus back on the toggle), choosing a destination (focus back on the toggle), a press outside,
// focus leaving the nav, and the viewport growing past the breakpoint. Without JavaScript the toggle stays `hidden` and the
// list is plain links. The state machine is DOM-free (tests/web/js/navmenu.test.js); the binder at the bottom is thin.
(function (root) {
  "use strict";

  var MEDIA = "(max-width: 40rem)";

  function initial() { return { open: false, collapsed: false, focusToggle: false }; }

  // `focusToggle` is a one-shot instruction for the binder ("put focus on the hamburger now"); every transition recomputes it.
  function reduce(state, ev) {
    var s = { open: !!(state && state.open), collapsed: !!(state && state.collapsed), focusToggle: false };
    var t = ev && ev.type;
    if (t === "collapsed") {
      s.collapsed = !!ev.value;
      if (!s.collapsed) { s.open = false; }
    } else if (!s.collapsed) {
      s.open = false;                       // wide layout: the links are always shown, there is nothing to open
    } else if (t === "toggle") {
      s.open = !s.open;
    } else if (s.open && (t === "escape" || t === "select")) {
      s.open = false; s.focusToggle = true;
    } else if (s.open && (t === "outside" || t === "focusout")) {
      s.open = false;
    }
    return s;
  }

  var api = { MEDIA: MEDIA, initial: initial, reduce: reduce };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.SGNavMenu = api;

  // ---- browser binder ------------------------------------------------------------------------------------------------
  function init() {
    var doc = root.document, nav = doc.getElementById("main-nav"), btn = doc.getElementById("nav-toggle");
    if (!nav || !btn || !root.matchMedia) { return; }
    var mq = root.matchMedia(MEDIA), state = initial();
    function send(ev) {
      state = reduce(state, ev);
      nav.setAttribute("data-open", state.open ? "true" : "false");
      btn.setAttribute("aria-expanded", state.open ? "true" : "false");
      if (state.focusToggle) { btn.focus(); }
    }
    btn.hidden = false;                     // rendered `hidden`: without JavaScript it could not work, so it is not offered
    nav.setAttribute("data-navmenu", "ready");
    send({ type: "collapsed", value: mq.matches });
    if (mq.addEventListener) { mq.addEventListener("change", function (e) { send({ type: "collapsed", value: e.matches }); }); }
    else if (mq.addListener) { mq.addListener(function (e) { send({ type: "collapsed", value: e.matches }); }); }
    btn.addEventListener("click", function () { send({ type: "toggle" }); });
    nav.addEventListener("click", function (e) {
      if (e.target && e.target.closest && e.target.closest("a[href]")) { send({ type: "select" }); }
    });
    doc.addEventListener("keydown", function (e) { if (e.key === "Escape" && state.open) { send({ type: "escape" }); } });
    doc.addEventListener("pointerdown", function (e) { if (state.open && !nav.contains(e.target)) { send({ type: "outside" }); } });
    nav.addEventListener("focusout", function (e) {
      if (state.open && e.relatedTarget && !nav.contains(e.relatedTarget)) { send({ type: "focusout" }); }
    });
  }
  if (root.document) {
    if (root.document.readyState === "loading" && !root.document.getElementById("main-nav")) { root.document.addEventListener("DOMContentLoaded", init); } else { init(); }
  }
})(this);
