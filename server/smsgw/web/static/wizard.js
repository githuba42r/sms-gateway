// DOM-free logic of the setup wizards (/admin/auth, /admin/fcm, /admin/email): which step is shown first, Back/Next bounds,
// keyboard, location.hash parsing (including the legacy anchors that now live inside a step), and the per-step status
// icon, taken from the SAME mapping as the Settings hub (setupstatus.js). Runs under node (tests/web/js/wizard.test.js)
// and in the browser (window.SGWizard); admin_wizard.js is the DOM layer.
(function (root) {
  "use strict";

  var SS = root.SGSetupStatus || (typeof require === "function" ? require("./setupstatus.js") : null);

  function clamp(i, n) {
    var k = Math.floor(Number(i));
    if (!(n > 0) || isNaN(k)) { return 0; }
    return Math.max(0, Math.min(n - 1, k));
  }
  function move(cur, n, dir) { return clamp(cur + dir, n); }
  function pager(cur, n) { return { backDisabled: cur <= 0, nextDisabled: cur >= n - 1 }; }
  function compactText(cur, n) { return "Step " + (cur + 1) + " of " + n; }
  function hashFor(i) { return "#step-" + (i + 1); }

  // "#step-N" (1-based) selects step N-1. Any other "#id" selects the step that contains an element with that id (the
  // old anchors such as #alt-proxy-nginx keep working) and names it as the element to scroll to.
  // steps = [{ids: [...]}] (every id found inside the step panel, the panel's own included).
  function parseHash(hash, steps) {
    var none = { step: null, target: null };
    if (typeof hash !== "string" || hash.charAt(0) !== "#" || hash.length < 2) { return none; }
    var m = /^#step-([1-9][0-9]*)$/.exec(hash);
    if (m) {
      var n = parseInt(m[1], 10);
      return n <= (steps || []).length ? { step: n - 1, target: null } : none;
    }
    var id = hash.slice(1);
    for (var i = 0; i < (steps || []).length; i++) {
      if ((steps[i].ids || []).indexOf(id) !== -1) { return { step: i, target: id }; }
    }
    return none;
  }

  // Address wins; otherwise the first REQUIRED step that is not complete; otherwise step 1 (optional steps never pull the page).
  function initialStep(statuses, hashStep) {
    if (typeof hashStep === "number") { return hashStep; }
    var list = statuses || [];
    for (var i = 0; i < list.length; i++) {
      var s = list[i];
      if (s && s.kind === "required" && s.state !== "complete") { return i; }
    }
    return 0;
  }

  // Left/Right move one step (no wrap: it is a sequence, not a ring); Home/End jump; anything else is not ours.
  function keyTarget(cur, n, key) {
    if (key === "ArrowRight") { return move(cur, n, 1); }
    if (key === "ArrowLeft") { return move(cur, n, -1); }
    if (key === "Home") { return 0; }
    if (key === "End") { return clamp(n - 1, n); }
    return null;
  }

  // What the DOM layer applies to every step: the stepper entry (number, title, aria-current, icon, colour class, label)
  // and whether its panel is hidden. The icon/label/class come from setupstatus.js so the wizard and the hub agree.
  function stepViews(titles, cur, statuses) {
    var n = titles.length, c = clamp(cur, n);
    return titles.map(function (t, i) {
      var v = SS.view((statuses || [])[i]);
      var on = i === c;
      return { number: i + 1, title: t, selected: on, ariaCurrent: on ? "step" : null, panelHidden: !on,
               icon: v.icon, cls: v.cls, label: v.label };
    });
  }

  // Without JavaScript nothing is hidden: the wizard only becomes a wizard (is-ready) once the DOM layer has run.
  function rootState(jsRan) {
    return jsRan ? { ready: true, rootClass: "wizard is-ready", panelsHidden: true }
                 : { ready: false, rootClass: "wizard", panelsHidden: false };
  }

  // A fresh statuses array with step `index` replaced by a setup-status style item ({kind, state}).
  function applyItem(statuses, index, item) {
    var out = (statuses || []).slice();
    out[index] = item ? { kind: item.kind, state: item.state } : out[index];
    return out;
  }

  // Deep link into the nested tab bar: show the stepper, the step heading AND the tab bar together when they fit on one screen
  // (scroll the stepper to the top), otherwise at least the tab bar at the top. Arguments are viewport coordinates (px).
  function scrollPlan(navTop, barBottom, viewportH) {
    var span = barBottom - navTop;
    return { to: isFinite(span) && isFinite(viewportH) && span <= viewportH - 8 ? "stepper" : "bar" };
  }

  var api = { scrollPlan: scrollPlan, clamp: clamp, move: move, pager: pager, compactText: compactText, hashFor: hashFor, parseHash: parseHash,
              initialStep: initialStep, keyTarget: keyTarget, stepViews: stepViews, rootState: rootState, applyItem: applyItem };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGWizard = api; }
})(this);
