// Theme preference (Task 33): system -> light -> dark. DOM-free core (tests/web/js/theme.test.js) plus a thin binder for the
// top-bar toggle (#theme-toggle). The saved choice lives in localStorage under smsgw.theme (a per-viewer convenience: every
// access is try/catch'd, so private mode or blocked storage just means "follow the system" and the page still renders).
// static/theme-init.js applies the saved choice before first paint; this file keeps the toggle in step afterwards.
(function (root) {
  "use strict";

  var KEY = "smsgw.theme";
  var MODES = ["system", "light", "dark"];
  var COLORS = { light: "#f6f7f9", dark: "#0f1216" };   // <meta name="theme-color"> (= --bg in app.css)
  var ICONS = { system: "monitor", light: "sun", dark: "moon" };
  var STATUS = { system: "Theme: follows system setting", light: "Theme: light", dark: "Theme: dark" };

  function normalize(v) { return typeof v === "string" && MODES.indexOf(v) >= 0 ? v : "system"; }
  function next(mode) { return MODES[(MODES.indexOf(normalize(mode)) + 1) % MODES.length]; }
  function attributeFor(mode) { var m = normalize(mode); return m === "system" ? null : m; }

  // The button shows the CURRENT mode's icon; its accessible name says what pressing it does (the NEXT mode).
  function describe(mode) {
    var m = normalize(mode), n = next(m);
    return { mode: m, icon: ICONS[m], next: n, label: "Theme: " + m + " \u2014 switch to " + n, status: STATUS[m] };
  }

  function apply(rootEl, mode) {
    var a = attributeFor(mode);
    if (a === null) { rootEl.removeAttribute("data-theme"); } else { rootEl.setAttribute("data-theme", a); }
  }

  function load(storage) {
    try { return normalize(storage && storage.getItem(KEY)); } catch (e) { return "system"; }
  }
  function save(storage, mode) {
    try { if (!storage) { return false; } storage.setItem(KEY, normalize(mode)); return true; } catch (e) { return false; }
  }

  function themeColor(mode, systemDark) {
    var m = normalize(mode);
    return COLORS[m === "system" ? (systemDark ? "dark" : "light") : m];
  }

  // Colours for the two <meta name="theme-color" media="(prefers-color-scheme: ...)"> tags: "system" leaves each media query to
  // its own colour; an explicit light/dark choice paints both the same.
  function metaColors(mode) {
    var m = normalize(mode);
    return m === "system" ? { light: COLORS.light, dark: COLORS.dark } : { light: COLORS[m], dark: COLORS[m] };
  }

  // One press: advance the mode FROM THE MODE THE PAGE IS IN (`current`, kept in memory by the caller), apply it, then try to
  // remember it. Reading it back from storage would make a blocked localStorage look like "system" on every press, so the
  // toggle would stick on "light". Without `current` (legacy callers) the saved mode is the starting point.
  function toggle(rootEl, storage, current) {
    var m = next(current === undefined ? load(storage) : current);
    apply(rootEl, m);
    return { mode: m, persisted: save(storage, m) };
  }

  // The state machine the binder uses: starts from the saved mode, then lives in memory.
  function controller(rootEl, storage) {
    var mode = load(storage);
    apply(rootEl, mode);
    return {
      mode: function () { return mode; },
      press: function () { var r = toggle(rootEl, storage, mode); mode = r.mode; return r; },
      set: function (m) { mode = normalize(m); apply(rootEl, mode); }
    };
  }

  var api = { KEY: KEY, MODES: MODES, COLORS: COLORS, normalize: normalize, next: next, attributeFor: attributeFor,
              describe: describe, apply: apply, load: load, save: save, themeColor: themeColor, metaColors: metaColors, toggle: toggle,
              controller: controller };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.SGTheme = api;

  // ---- browser binder ------------------------------------------------------------------------------------------------
  function storage() { try { return root.localStorage; } catch (e) { return null; } }

  function paint(btn, status, mode) {
    var d = describe(mode), use = btn.querySelector("use");
    btn.setAttribute("aria-label", d.label); btn.setAttribute("title", d.label); btn.setAttribute("data-tip", d.label);
    btn.setAttribute("data-theme-mode", d.mode);
    if (use) { use.setAttribute("href", "#i-" + d.icon); }
    if (status) { status.textContent = d.status; }
    var metas = root.document.querySelectorAll('meta[name="theme-color"]'), colors = metaColors(d.mode);
    for (var i = 0; i < metas.length; i++) {
      var dark = /dark/.test(metas[i].getAttribute("media") || "");
      metas[i].setAttribute("content", dark ? colors.dark : colors.light);
    }
  }

  function init() {
    var doc = root.document, btn = doc.getElementById("theme-toggle"), status = doc.getElementById("theme-status");
    if (!btn) { return; }
    var ctl = controller(doc.documentElement, storage());
    btn.hidden = false;              // rendered `hidden`: without JavaScript the toggle could not work, so it is not offered
    paint(btn, null, ctl.mode());    // the live region stays empty on load: only a press announces
    btn.addEventListener("click", function () { var r = ctl.press(); paint(btn, status, r.mode); });
  }
  if (root.document) {
    if (root.document.readyState === "loading") { root.document.addEventListener("DOMContentLoaded", init); } else { init(); }
  }
})(this);
