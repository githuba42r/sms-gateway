// Pure state machine for the sign-in tab (no DOM, no network). signin.js feeds it events and renders the state.
// form -> authorizing (the server's sign-in page is open in a window) -> exchanging (POST /oauth/token) -> done, or back to form
// with the reason. What was typed in the server field is kept through every failure; after sign out the stored server prefills it.
(function (root) {
  "use strict";

  var MESSAGES = {
    authorizing: "Finish signing in in the window that opened.",
    exchanging: "Getting this browser's token...",
    unknown: "Sign-in could not be completed. Start again."
  };

  // cfg: the stored config ({server} is remembered after sign out). focus: which control gets the focus.
  function initial(cfg) {
    var server = (cfg && cfg.server) || "";
    return { phase: "form", server: server, message: "", focus: server ? "signin" : "server" };
  }
  function copy(s, patch) { var o = {}; Object.keys(s).forEach(function (k) { o[k] = s[k]; }); Object.keys(patch).forEach(function (k) { o[k] = patch[k]; }); return o; }

  // ev: edit{server} | invalid{message} | start{server} | authorized | failed{message} | completed
  function reduce(s, ev) {
    switch (ev.type) {
      case "edit": return s.phase === "form" ? copy(s, { server: String(ev.server == null ? "" : ev.server) }) : s;
      case "invalid": return s.phase === "form" ? copy(s, { message: ev.message || MESSAGES.unknown, focus: "server" }) : s;
      case "start": return s.phase === "form" ? copy(s, { phase: "authorizing", server: ev.server != null ? ev.server : s.server, message: MESSAGES.authorizing }) : s;
      case "authorized": return s.phase === "authorizing" ? copy(s, { phase: "exchanging", message: MESSAGES.exchanging }) : s;
      case "failed": return s.phase === "authorizing" || s.phase === "exchanging" ? copy(s, { phase: "form", message: ev.message || MESSAGES.unknown, focus: "signin" }) : s;
      case "completed": return s.phase === "authorizing" || s.phase === "exchanging" ? copy(s, { phase: "done", message: "", focus: "close" }) : s;
      default: return s;
    }
  }

  // A sign-in is under way: the button and the field are locked.
  function isBusy(s) { return s.phase === "authorizing" || s.phase === "exchanging"; }

  var model = { initial: initial, reduce: reduce, isBusy: isBusy, MESSAGES: MESSAGES };
  if (typeof module !== "undefined" && module.exports) { module.exports = model; } else { root.SGSigninModel = model; }
})(typeof self !== "undefined" ? self : this);
