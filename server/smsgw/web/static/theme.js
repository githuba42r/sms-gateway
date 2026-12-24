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
    return { mode: m, icon: ICONS[m], next: n, label: "Switch to " + n + " theme", status: STATUS[m] };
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

  // One press: advance the mode, apply it, remember it (if the browser lets us).
  function toggle(rootEl, storage) {
    var m = next(load(storage));
    apply(rootEl, m);
    return { mode: m, persisted: save(storage, m) };
  }

  var api = { KEY: KEY, MODES: MODES, COLORS: COLORS, normalize: normalize, next: next, attributeFor: attributeFor,
              describe: describe, apply: apply, load: load, save: save, themeColor: themeColor, toggle: toggle };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.SGTheme = api;

  // ---- browser binder ------------------------------------------------------------------------------------------------
  function storage() { try { return root.localStorage; } catch (e) { return null; } }
  function systemDark() { try { return !!(root.matchMedia && root.matchMedia("(prefers-color-scheme: dark)").matches); } catch (e) { return false; } }

  function paint(btn, status, mode) {
    var d = describe(mode), use = btn.querySelector("use");
    btn.setAttribute("aria-label", d.label); btn.setAttribute("title", d.label); btn.setAttribute("data-tip", d.label);
    btn.setAttribute("data-theme-mode", d.mode);
    if (use) { use.setAttribute("href", "#i-" + d.icon); }
    if (status) { status.textContent = d.status; }
    var meta = root.document.querySelector('meta[name="theme-color"]');
    if (meta) { meta.setAttribute("content", themeColor(d.mode, systemDark())); }
  }

  function init() {
    var doc = root.document, btn = doc.getElementById("theme-toggle"), status = doc.getElementById("theme-status");
    if (!btn) { return; }
    var mode = load(storage());
    apply(doc.documentElement, mode);
    paint(btn, null, mode);          // the live region stays empty on load: only a press announces
    btn.addEventListener("click", function () {
      var r = toggle(doc.documentElement, storage());
      mode = r.mode; paint(btn, status, mode);
    });
    if (root.matchMedia) {
      var mq = root.matchMedia("(prefers-color-scheme: dark)");
      var onChange = function () { if (mode === "system") { paint(btn, null, mode); } };
      if (mq.addEventListener) { mq.addEventListener("change", onChange); }
    }
  }
  if (root.document) {
    if (root.document.readyState === "loading") { root.document.addEventListener("DOMContentLoaded", init); } else { init(); }
  }
})(this);
