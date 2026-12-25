// Pure state machine for the sign-in tab (no DOM, no network). signin.js feeds it events and renders the state.
// Sign in with your phone (spec 2026-12-26 section 9.2), the only way the extension signs in:
//   form -> starting (POST /oauth/phone/start) -> waiting (number, countdown, Resend, Cancel; polling status)
//        -> completing (complete, then POST /oauth/token) -> (code -> completing ->) done
//   (codeStep: the completing phase came from the code step, so the code form stays on screen, locked)
//   failed from any live phase (denied, expired, cancelled, ...), back to the form with "Start again"; a start that fails
//   (bad address, no access, refused) returns to the form with the reason.
// What was typed (server, email or mobile) is kept through every failure; after sign out the stored server prefills the field.
(function (root) {
  "use strict";

  var EXPIRES_DEFAULT = 120, RESEND_COOLDOWN = 30;

  // Generic wording only: no message says whether an account, a phone or a number exists.
  var MESSAGES = {
    denied: "The sign-in was not approved.",
    expired: "The request expired. Start again.",
    cancelled: "The sign-in was cancelled.",
    superseded: "A newer sign-in request replaced this one. Start again.",
    suspended: "Sign-in with your phone is not available right now. Try again later.",
    network: "Cannot reach the server. Check the connection and start again.",
    unknown: "Sign-in could not be completed. Start again.",
    starting: "Sending the request to your phone...",
    completing: "Getting this browser's token...",
    resent: "A new request was sent. Check the number again."
  };

  // cfg: the stored config ({server} is remembered after sign out). keep: {server, identifier} typed earlier (Start again).
  function initial(cfg, keep) {
    var server = (keep && keep.server != null ? keep.server : (cfg && cfg.server)) || "";
    var identifier = (keep && keep.identifier) || "";
    return { phase: "form", server: server, identifier: identifier, number: null, remaining: 0, resendIn: 0, resending: false,
      reason: null, message: "", emailRecovery: false, codeStep: false, codeError: "", focus: server ? "identifier" : "server" };
  }
  function copy(s, patch) { var o = {}; Object.keys(s).forEach(function (k) { o[k] = s[k]; }); Object.keys(patch).forEach(function (k) { o[k] = patch[k]; }); return o; }
  function fail(s, reason, message) {
    return copy(s, { phase: "failed", reason: reason || "unknown", message: message || MESSAGES[reason] || MESSAGES.unknown, resending: false, focus: "restart" });
  }
  function str(v) { return String(v == null ? "" : v); }

  // Server status answer -> event for the reducer. Unknown values fail generically.
  function statusEvent(status, d) {
    switch (status) {
      case "pending": return { type: "pending", resend_in: d && d.resend_in };
      case "approved": case "awaiting_code": return { type: "approved" };
      case "denied": case "expired": case "cancelled": case "superseded": case "suspended": return { type: "failed", reason: status };
      default: return { type: "failed", reason: "unknown" };
    }
  }

  // ev: edit{server?,identifier?} | invalid{message,field} | start | startFailed{message,field?} | started{number,expires_in,resend_in?} |
  //     resume{number,remaining} | tick | resend | resent{number,expires_in,resend_in?} | resendFailed{resend_in?,message?} |
  //     pending{resend_in?} | approved | totpRequired{emailRecovery} | codeSubmit | codeRejected{message} | completed |
  //     failed{reason,message?} | cancel | reset
  function reduce(s, ev) {
    switch (ev.type) {
      case "edit":
        if (s.phase !== "form") { return s; }
        return copy(s, { server: ev.server != null ? str(ev.server) : s.server, identifier: ev.identifier != null ? str(ev.identifier) : s.identifier });
      case "invalid": return s.phase === "form" ? copy(s, { message: ev.message || MESSAGES.unknown, focus: ev.field === "identifier" ? "identifier" : "server" }) : s;
      case "start": return s.phase === "form" ? copy(s, { phase: "starting", message: MESSAGES.starting, reason: null, codeError: "" }) : s;
      case "startFailed": return s.phase === "starting" ? copy(s, { phase: "form", message: ev.message || MESSAGES.unknown, focus: ev.field || "start" }) : s;
      case "started": case "resume":
        if (ev.type === "started" ? s.phase !== "starting" : s.phase !== "form") { return s; }
        return copy(s, { phase: "waiting", number: ev.number, remaining: ev.expires_in != null ? ev.expires_in : (ev.remaining != null ? ev.remaining : EXPIRES_DEFAULT),
          resendIn: ev.resend_in != null ? ev.resend_in : RESEND_COOLDOWN, message: "", reason: null, focus: "title" });
      case "tick":
        if (s.phase !== "waiting") { return s; }
        if (s.remaining <= 1) { return fail(copy(s, { remaining: 0 }), "expired"); }
        return copy(s, { remaining: s.remaining - 1, resendIn: Math.max(0, s.resendIn - 1) });
      case "resend": return canResend(s) ? copy(s, { resending: true, message: "" }) : s;
      // A Resend is a new request (new number, new countdown); the server supersedes the older one.
      case "resent":
        if (s.phase !== "waiting" || !s.resending) { return s; }
        return copy(s, { resending: false, number: ev.number, remaining: ev.expires_in != null ? ev.expires_in : EXPIRES_DEFAULT,
          resendIn: ev.resend_in != null ? ev.resend_in : RESEND_COOLDOWN, message: MESSAGES.resent });
      case "resendFailed":
        if (s.phase !== "waiting" || !s.resending) { return s; }
        return copy(s, { resending: false, resendIn: ev.resend_in != null ? ev.resend_in : RESEND_COOLDOWN, message: ev.message || "" });
      case "pending":
        if (s.phase !== "waiting" || s.resending) { return s; }
        return typeof ev.resend_in === "number" && ev.resend_in > s.resendIn ? copy(s, { resendIn: Math.floor(ev.resend_in) }) : s;
      case "approved": return s.phase === "waiting" ? copy(s, { phase: "completing", resending: false, message: MESSAGES.completing, focus: "title" }) : s;
      case "totpRequired": return s.phase === "completing" ? copy(s, { phase: "code", codeStep: true, emailRecovery: !!ev.emailRecovery, codeError: "", message: "", focus: "code" }) : s;
      case "codeSubmit": return s.phase === "code" ? copy(s, { phase: "completing", codeError: "", message: MESSAGES.completing }) : s;
      case "codeRejected":
        if (s.phase !== "code" && s.phase !== "completing") { return s; }
        return copy(s, { phase: "code", codeError: ev.message || "That code was not accepted.", message: "", focus: "code" });
      case "completed": return s.phase === "completing" ? copy(s, { phase: "done", message: "", focus: "close" }) : s;
      case "failed": return isLive(s) ? fail(s, ev.reason, ev.message) : s;
      case "cancel": return isLive(s) ? fail(s, "cancelled") : s;
      case "reset": return s.phase === "failed" ? copy(initial(null, s), { focus: "start" }) : s;
      default: return s;
    }
  }

  function canResend(s) { return s.phase === "waiting" && s.resendIn <= 0 && !s.resending; }
  // A request is under way: the form is locked and no second sign-in may start.
  function isBusy(s) { return s.phase === "starting" || s.phase === "completing"; }
  // A phone request exists (its poll secret is in storage.session).
  function isLive(s) { return s.phase === "waiting" || s.phase === "completing" || s.phase === "code"; }
  function clock(sec) { sec = Math.max(0, sec | 0); var m = Math.floor(sec / 60), r = sec % 60; return m + ":" + (r < 10 ? "0" : "") + r; }

  var model = { initial: initial, reduce: reduce, statusEvent: statusEvent, canResend: canResend, isLive: isLive, isBusy: isBusy, clock: clock,
    MESSAGES: MESSAGES, EXPIRES_DEFAULT: EXPIRES_DEFAULT, RESEND_COOLDOWN: RESEND_COOLDOWN };
  if (typeof module !== "undefined" && module.exports) { module.exports = model; } else { root.SGSigninModel = model; }
})(typeof self !== "undefined" ? self : this);
