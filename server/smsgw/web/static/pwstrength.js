// Password strength estimate for the three-bar meter (tests/web/js/pwstrength.test.js). A guide for the person typing, never a
// rule: the only rule is the length (the server enforces it too). The estimate comes from zxcvbn (static/vendor/zxcvbn.js, loaded
// the first time a password field is used, ~800 KB); until it has loaded, and where it cannot load, a simple length-and-variety
// estimate stands in. Runs under node and in the browser (window.SGPwStrength).
(function (root) {
  "use strict";
  var MIN = 8, LABELS = ["", "Weak", "Medium", "Strong"];
  var COMMON = /^(password|passw0rd|qwerty|letmein|welcome|admin|iloveyou|123456|abc123|monkey|dragon)/i;

  // the stand-in estimate: 1 weak, 2 medium, 3 strong
  function simple(pw) {
    var classes = (/[a-z]/.test(pw) ? 1 : 0) + (/[A-Z]/.test(pw) ? 1 : 0) + (/[0-9]/.test(pw) ? 1 : 0) + (/[^A-Za-z0-9]/.test(pw) ? 1 : 0);
    var distinct = {}; pw.split("").forEach(function (c) { distinct[c] = 1; });
    var variety = Object.keys(distinct).length;
    if (variety <= 3 || COMMON.test(pw)) { return 1; }
    var points = (pw.length >= 12 ? 2 : pw.length >= 10 ? 1 : 0) + (pw.length >= 16 ? 1 : 0) + (classes >= 3 ? 1 : 0);
    if (variety < pw.length / 2) { points = Math.min(points, 2); }
    return points >= 4 ? 3 : points >= 2 ? 2 : 1;
  }

  // -> {level: 0..3, label, ok: length >= 8, hint}. zx: the zxcvbn function (optional); inputs: words to penalise (username, email).
  function strength(pw, zx, inputs) {
    pw = String(pw || "");
    if (!pw) { return { level: 0, label: "Enter a password.", ok: false, hint: "" }; }
    if (pw.length < MIN) { return { level: 1, label: "Weak: too short, at least " + MIN + " characters", ok: false, hint: "" }; }
    var level = 0, hint = "";
    if (typeof zx === "function") {
      var r = zx(pw.slice(0, 100), inputs || []);
      level = r.score <= 1 ? 1 : r.score === 2 ? 2 : 3;      // zxcvbn 0-1 weak, 2 medium, 3-4 strong
      hint = (r.feedback && (r.feedback.warning || (r.feedback.suggestions || [])[0])) || "";
    } else { level = simple(pw); }
    return { level: level, label: LABELS[level], ok: true, hint: level < 3 ? hint : "" };
  }

  var api = { strength: strength, MIN: MIN, update: function () {}, wire: function () {} };

  if (typeof document !== "undefined") {
    var loading = null;
    var zxFn = function () { return typeof root.zxcvbn === "function" ? root.zxcvbn : null; };
    // load zxcvbn once, on the first use; the meter refreshes when it arrives
    var load = function (then) {
      if (zxFn()) { return then(); }
      if (loading) { return loading.push(then); }
      loading = [then];
      var s = document.createElement("script");
      s.src = "/static/vendor/zxcvbn.js";
      s.onload = function () { var q = loading; loading = null; q.forEach(function (f) { f(); }); };
      s.onerror = function () { loading = null; };            // the stand-in estimate stays
      document.head.appendChild(s);
    };
    // box: element holding .pw-bars (data-level) and .pw-label
    api.update = function (box, password, inputs) {
      var r = strength(password, zxFn(), inputs), bars = box.querySelector(".pw-bars"), t = box.querySelector(".pw-label");
      bars.setAttribute("data-level", String(r.level));
      t.textContent = r.label + (r.hint ? " (" + r.hint + ")" : "");
      box.setAttribute("data-ok", r.ok ? "1" : "0");
      if (password && !zxFn()) { load(function () { api.update(box, password, inputs); }); }
      return r;
    };
    // every [data-pw-meter] box follows the password field in the label just before it
    api.wire = function () {
      Array.prototype.forEach.call(document.querySelectorAll("[data-pw-meter]"), function (box) {
        var label = box.previousElementSibling, input = label && label.querySelector("input");
        if (!input || box.getAttribute("data-wired")) { return; }
        box.setAttribute("data-wired", "1");
        function show() { api.update(box, input.value); }
        input.addEventListener("input", show);
        input.addEventListener("focus", function () { load(show); });
        if (input.form) { input.form.addEventListener("reset", function () { setTimeout(show, 0); }); }
        show();
      });
    };
    if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", api.wire); } else { api.wire(); }
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGPwStrength = api; }
})(typeof window !== "undefined" ? window : this);
