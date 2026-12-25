// Pure state machine for the sign-in tab (no DOM, no network). signin.js feeds it events and renders the state.
// Phone:   form -> starting -> waiting -> completing -> (code ->) done, or failed from any live phase.
// Account: form -> authorizing (the server's page is open in a window) -> exchanging (POST /oauth/token) -> done, or back to
//          form with the reason (the user retries either way from the same form).
(function (root) {
  "use strict";

  var EXPIRES_DEFAULT = 120, RESEND_COOLDOWN = 30;

  // Generic wording only: no message says whether an account, a phone or a number exists.
  var MESSAGES = {
    denied: "The sign-in was not approved.",
    expired: "The request expired. Start again.",
    cancelled: "The sign-in was cancelled.",
    superseded: "A newer sign-in request replaced this one. Start again.",
    suspended: "Phone sign-in is not available right now. Try again later or use an API token.",
    network: "Cannot reach the server. Check the connection and start again.",
    unknown: "Sign-in could not be completed. Start again.",
    authorizing: "Finish signing in in the window that opened.",
    exchanging: "Getting this browser's token..."
  };

  function initial() {
    return { phase: "form", number: null, remaining: 0, resendIn: 0, reason: null, message: "", emailRecovery: false, codeError: "" };
  }
  function copy(s, patch) { var o = {}; Object.keys(s).forEach(function (k) { o[k] = s[k]; }); Object.keys(patch).forEach(function (k) { o[k] = patch[k]; }); return o; }
  function fail(s, reason, message) { return copy(s, { phase: "failed", reason: reason, message: message || MESSAGES[reason] || MESSAGES.unknown }); }

  // Server status string -> event for the reducer. Unknown values fail generically.
  function statusEvent(status) {
    switch (status) {
      case "pending": return { type: "pending" };
      case "approved": case "awaiting_code": return { type: "approved" };
      case "denied": case "expired": case "cancelled": case "superseded": case "suspended": return { type: "failed", reason: status };
      default: return { type: "failed", reason: "unknown" };
    }
  }

  // ev: start | started{expires_in,resend_in?,number} | startFailed{message} | tick | resendOk{resend_in?} | pending |
  //     approved | totpRequired{emailRecovery} | codeRejected{message} | completed | failed{reason,message?} |
  //     cancel | reset | resume{number,remaining} | oauthStart | oauthAuthorized | oauthFailed{message}
  function reduce(s, ev) {
    switch (ev.type) {
      case "oauthStart": return s.phase === "form" || s.phase === "failed" ? copy(s, { phase: "authorizing", message: MESSAGES.authorizing, reason: null }) : s;
      case "oauthAuthorized": return s.phase === "authorizing" ? copy(s, { phase: "exchanging", message: MESSAGES.exchanging }) : s;
      case "oauthFailed": return s.phase === "authorizing" || s.phase === "exchanging" ? copy(s, { phase: "form", message: ev.message || MESSAGES.unknown }) : s;
      case "start": return s.phase === "form" || s.phase === "failed" ? copy(s, { phase: "starting", message: "", reason: null }) : s;
      case "startFailed": return copy(s, { phase: "form", message: ev.message || MESSAGES.unknown });
      case "started": case "resume":
        return copy(s, { phase: "waiting", number: ev.number, remaining: ev.expires_in != null ? ev.expires_in : (ev.remaining != null ? ev.remaining : EXPIRES_DEFAULT),
          resendIn: ev.resend_in != null ? ev.resend_in : RESEND_COOLDOWN, message: "", reason: null });
      case "tick":
        if (s.phase !== "waiting") { return s; }
        if (s.remaining <= 1) { return fail(copy(s, { remaining: 0 }), "expired"); }
        return copy(s, { remaining: s.remaining - 1, resendIn: Math.max(0, s.resendIn - 1) });
      case "resendOk": return s.phase === "waiting" ? copy(s, { resendIn: ev.resend_in != null ? ev.resend_in : RESEND_COOLDOWN }) : s;
      case "pending": return s;
      case "approved": return s.phase === "waiting" ? copy(s, { phase: "completing" }) : s;
      case "totpRequired": return copy(s, { phase: "code", emailRecovery: !!ev.emailRecovery, codeError: "" });
      case "codeRejected": return s.phase === "code" ? copy(s, { codeError: ev.message || "That code was not accepted." }) : s;
      case "completed": return s.phase === "form" || s.phase === "starting" || s.phase === "failed" ? s : copy(s, { phase: "done", message: "" });
      case "failed": return s.phase === "done" ? s : fail(s, ev.reason, ev.message);
      case "cancel": return s.phase === "waiting" || s.phase === "completing" || s.phase === "code" ? fail(s, "cancelled") : s;
      case "reset": return initial();
      default: return s;
    }
  }

  function canResend(s) { return s.phase === "waiting" && s.resendIn <= 0; }
  // A request is under way: neither sign-in button may start another one.
  function isBusy(s) { return s.phase === "starting" || s.phase === "authorizing" || s.phase === "exchanging"; }
  function isLive(s) { return s.phase === "waiting" || s.phase === "completing" || s.phase === "code"; }
  function clock(sec) { var m = Math.floor(sec / 60), r = sec % 60; return m + ":" + (r < 10 ? "0" : "") + r; }

  var model = { initial: initial, reduce: reduce, statusEvent: statusEvent, canResend: canResend, isLive: isLive, isBusy: isBusy, clock: clock, MESSAGES: MESSAGES, EXPIRES_DEFAULT: EXPIRES_DEFAULT, RESEND_COOLDOWN: RESEND_COOLDOWN };
  if (typeof module !== "undefined" && module.exports) { module.exports = model; } else { root.SGSigninModel = model; }
})(typeof self !== "undefined" ? self : this);
