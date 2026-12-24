// Loaded synchronously in <head> (no defer/async; the CSP forbids inline scripts): applies the saved theme before first
// paint so there is no flash of the wrong scheme. Kept tiny and self-contained; the full logic is in theme.js.
(function () {
  try {
    var v = window.localStorage.getItem("smsgw.theme");
    if (v === "light" || v === "dark") { document.documentElement.setAttribute("data-theme", v); }
  } catch (e) { /* storage blocked: follow the system setting */ }
})();
