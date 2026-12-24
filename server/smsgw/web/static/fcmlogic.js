// DOM-free logic for /admin/fcm: view model (configured vs not), the validation state machine and a timeout race.
// Runs under node (tests/web/js/fcmlogic.test.js) and in the browser (window.SGFcmLogic).
(function (root) {
  "use strict";

  var TIMEOUT_TEXT = "Timed out waiting for the server — check the server's network access to Google (oauth2.googleapis.com).";

  function viewModel(s, fmt) {
    var f = fmt || function (ts) { return new Date(ts * 1000).toLocaleString(); };
    var hasOptions = !!(s.client_options && s.client_options.projectId);
    var v = { configured: !!s.configured, source: s.source || null, projectId: s.project_id || null,
              showUpload: !s.configured, showReinit: !!s.configured,
              showReset: !!s.configured || hasOptions, resetDisabled: false, resetNote: "", summary: "" };
    if (!s.configured) { return v; }
    if (s.source === "file") {
      // A file-sourced key is read-only here; only client options (if any) can be reset from the UI.
      v.resetDisabled = !hasOptions;
      v.resetNote = hasOptions
        ? "The service account comes from the FCM_SERVICE_ACCOUNT file on the server; Reset clears the client options only. To change the key, edit the file or unset the variable and restart the server."
        : "Configured from the FCM_SERVICE_ACCOUNT file on the server; it cannot be removed here. To change it, edit the file (or unset FCM_SERVICE_ACCOUNT) and restart the server.";
      v.summary = "Service account loaded from the server's FCM_SERVICE_ACCOUNT file — project " + v.projectId;
    } else {
      v.summary = "Service account stored (encrypted) — project " + v.projectId +
        (s.stored_ts ? ", stored " + f(s.stored_ts) : "");
    }
    return v;
  }

  function initial() { return { phase: "idle", busy: false, message: "", what: "" }; }

  function step(s, ev) {
    switch (ev.type) {
      case "start":
        if (s.busy) { return s; }
        return { phase: "validating", busy: true, message: "", what: ev.what || "Validating with Google" };
      case "success": return { phase: "ok", busy: false, message: ev.message || "", what: "" };
      case "failure": return { phase: "error", busy: false, message: ev.message || "Request failed", what: "" };
      case "timeout": return { phase: "error", busy: false, message: TIMEOUT_TEXT, what: "" };
      default: return s;
    }
  }

  function statusText(s) {
    if (s.phase === "validating") { return s.what + "…"; }
    if (s.phase === "ok") { return "✓ " + s.message; }
    if (s.phase === "error") { return s.message; }
    return "";
  }

  function successMessage(projectId, stored) {
    return "Validated: token obtained for project " + projectId + (stored ? " (stored encrypted)" : "");
  }

  // Resolves to the promise's value, or {timedOut:true} if ms elapse first. timers = {set, clear} (injectable).
  function withTimeout(p, ms, timers) {
    var t = timers || { set: function (f, m) { return setTimeout(f, m); }, clear: function (h) { clearTimeout(h); } };
    return new Promise(function (resolve) {
      var h = t.set(function () { resolve({ timedOut: true }); }, ms);
      p.then(function (v) { t.clear(h); resolve(v); }, function (e) { t.clear(h); resolve({ status: 0, ok: false, data: { error: String(e) } }); });
    });
  }

  // The Step 1 fields are only (re)filled from the server on first load, after a successful options save and after a
  // Reset that cleared them; every other refresh must leave what the person typed untouched.
  function shouldFillOptions(reason) { return reason === "load" || reason === "optionsSaved" || reason === "resetCleared"; }

  var RESET_DEFAULT = "keep";
  function resetPath(choice) { return "/api/v1/admin/fcm" + (choice === "clear" ? "" : "?keep_client_options=1"); }
  function resetDoneText(choice, stillConfigured) {
    if (stillConfigured) { return "Stored key removed, but push is still configured from the FCM_SERVICE_ACCOUNT file."; }
    return "Reset done: stored key removed, " + (choice === "clear" ? "client options cleared" : "client options kept") +
      ". Paste or upload a new key to configure Firebase again.";
  }

  var api = { shouldFillOptions: shouldFillOptions, RESET_DEFAULT: RESET_DEFAULT, resetPath: resetPath,
              resetDoneText: resetDoneText, viewModel: viewModel, initial: initial, step: step, statusText: statusText,
              successMessage: successMessage, withTimeout: withTimeout, TIMEOUT_TEXT: TIMEOUT_TEXT };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGFcmLogic = api; }
})(this);
