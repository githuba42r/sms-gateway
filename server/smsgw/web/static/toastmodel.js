// Task 63: lifetime of a green confirmation message, DOM-free so node tests it (tests/web/js/toastmodel.test.js) and the browser
// uses it as window.SGToast. app.js binds one controller to each message element (SG.toast.attach).
// States: idle -> showing -> (held while hovered / focused) -> fading -> gone. dismiss() goes straight to gone (no fade).
// Timers come from the caller so tests drive them with a fake clock.
(function (root) {
  "use strict";

  var DEFAULT_MS = 15000, FADE_MS = 400;
  var duration = DEFAULT_MS;
  function setDuration(ms) { duration = (typeof ms === "number" && ms > 0) ? ms : DEFAULT_MS; }
  function getDuration() { return duration; }

  // o: { setTimeout, clearTimeout, reducedMotion() -> bool, duration (default: the module value, read at start), fadeMs,
  //      onFade(), onGone() }
  function create(o) {
    var st = "idle", timer = null, holds = {}, held = 0, fade = typeof o.fadeMs === "number" ? o.fadeMs : FADE_MS;
    function clearTimer() { if (timer !== null) { o.clearTimeout(timer); timer = null; } }
    function arm() {
      clearTimer();
      var ms = typeof o.duration === "number" ? o.duration : duration;
      timer = o.setTimeout(function () { timer = null; beginFade(); }, ms);
    }
    function gone() { if (st === "gone") { return; } st = "gone"; clearTimer(); if (o.onGone) { o.onGone(); } }
    function beginFade() {
      if (st !== "showing") { return; }
      if (o.reducedMotion && o.reducedMotion()) { gone(); return; }   // no animation: remove at once
      st = "fading"; if (o.onFade) { o.onFade(); }
      timer = o.setTimeout(function () { timer = null; gone(); }, fade);
    }
    return {
      start: function () { if (st !== "idle") { return; } st = "showing"; if (!held) { arm(); } },
      // A hold is a named reason to keep the message up (pointer over it, keyboard focus inside it). While any is set the timer
      // is stopped; when the last one is released the full duration starts again so the user can finish reading or copying.
      hold: function (name, on) {
        if (st === "gone" || st === "idle") { holds[name] = !!on; held = Object.keys(holds).filter(function (k) { return holds[k]; }).length; return; }
        holds[name] = !!on; held = Object.keys(holds).filter(function (k) { return holds[k]; }).length;
        if (st === "fading") { if (held && on) { clearTimer(); st = "showing"; if (o.onRevive) { o.onRevive(); } } return; }
        if (held) { clearTimer(); } else { arm(); }
      },
      dismiss: function () { gone(); },
      cancel: function () { clearTimer(); st = "gone"; },      // replaced by a newer message: no callbacks, no stale timer
      state: function () { return st; }
    };
  }

  var api = { DEFAULT_MS: DEFAULT_MS, FADE_MS: FADE_MS, create: create, setDuration: setDuration, getDuration: getDuration };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGToast = api; }
})(typeof window !== "undefined" ? window : globalThis);
