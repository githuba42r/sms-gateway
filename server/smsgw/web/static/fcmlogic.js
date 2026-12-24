// DOM-free logic for /admin/fcm: view model (configured vs not), the validation state machine and a timeout race.
// Runs under node (tests/web/js/fcmlogic.test.js) and in the browser (window.SGFcmLogic).
(function (root) {
  "use strict";

  var TIMEOUT_TEXT = "Timed out waiting for the server — check the server's network access to Google (oauth2.googleapis.com).";

  var OPT_ORDER = ["projectId", "applicationId", "gcmSenderId", "apiKey"];
  function optionsComplete(co) {
    return !!co && typeof co === "object" && OPT_ORDER.every(function (k) { return typeof co[k] === "string" && co[k].trim() !== ""; });
  }

  // s = GET /api/v1/admin/fcm. Both files follow "view + Reset": once stored they are shown read-only and the only
  // way to change them is a confirmed Reset followed by adding the file again.
  function viewModel(s, fmt) {
    var f = fmt || function (ts) { return new Date(ts * 1000).toLocaleString(); };
    var complete = optionsComplete(s.client_options);
    var has = !!s.configured || !!s.source;     // a key exists (stored, or from the file) whether or not it can be used
    var unusable = has && !s.configured;
    var v = { configured: !!s.configured, source: s.source || null, projectId: s.project_id || null,
              unusable: unusable, error: unusable ? (s.stored_error || "the service account cannot be used") : "",
              showUpload: !has, showHowTo: !has, showReinit: has,
              showReset: has, resetDisabled: false, resetNote: "", summary: "",
              options: { complete: complete, showEdit: !complete, showView: complete, showReset: complete,
                         rows: complete ? OPT_ORDER.map(function (k) { return { label: k, value: s.client_options[k] }; }) : [] } };
    if (!has) { return v; }
    var stored = s.stored_ts ? ", stored " + f(s.stored_ts) : "";
    if (s.source === "file") {
      // A file-sourced key is read-only here and cannot be reset from the UI.
      v.resetDisabled = true;
      v.resetNote = "The service account comes from the FCM_SERVICE_ACCOUNT file on the server, so it cannot be reset here. To change it, edit the file (or unset FCM_SERVICE_ACCOUNT) and restart the server.";
      v.summary = s.configured ? "Service account loaded from the server's FCM_SERVICE_ACCOUNT file — project " + v.projectId
        : "The server's FCM_SERVICE_ACCOUNT file cannot be used";
    } else if (!s.configured) {
      v.summary = "A service account is stored (encrypted) but cannot be used" + stored + ". Press the red trash-can button (Reset service-account key), confirm, then add the key again.";
    } else {
      v.summary = "Service account stored (encrypted) — project " + v.projectId + stored;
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

  // The Step 1 fields are only (re)filled from the server on first load, after a successful options save and after the
  // client options were reset; every other refresh must leave what the person typed untouched.
  function shouldFillOptions(reason) { return reason === "load" || reason === "optionsSaved" || reason === "optionsReset"; }

  // One Reset per file. The server refuses a DELETE without {"confirm":"reset"} (422 confirmation_required).
  var RESETS = {
    sa: { path: "/api/v1/admin/fcm", title: "Reset the service-account key?",
          deletes: ["The stored service-account key (the private key is deleted from this server; the client options are kept)."],
          confirmLabel: "Yes, reset the service-account key" },
    opts: { path: "/api/v1/admin/fcm/client-options", title: "Reset the client options?",
            deletes: ["The four saved client options: projectId, applicationId, gcmSenderId and apiKey (the service-account key is kept)."],
            confirmLabel: "Yes, reset the client options" }
  };
  var CONSEQUENCE = "Sending messages will return 503 and phones can't be woken until you set this up again.";
  function resetRequest(target) {
    var r = RESETS[target];
    return r ? { method: "DELETE", path: r.path, body: { confirm: "reset" } } : null;
  }
  function resetCopy(target) {
    var r = RESETS[target];
    return r ? { title: r.title, deletes: r.deletes.slice(), consequence: CONSEQUENCE, ack: "I understand", confirmLabel: r.confirmLabel } : null;
  }
  function resetDoneText(target, stillConfigured) {
    if (target === "opts") { return "Client options removed. Choose google-services.json again to add them."; }
    if (stillConfigured) { return "Stored key removed, but push is still configured from the FCM_SERVICE_ACCOUNT file."; }
    return "Service-account key removed. Paste or upload a new key to configure Firebase again.";
  }

  // The in-page confirmation: closed -> open (unticked) -> tick -> confirm. Cancel and Escape abort and forget the tick.
  // confirmStep returns the next state; fire is true only for a confirm on an open, ticked panel.
  function confirmInitial() { return { open: false, ticked: false, fire: false }; }
  function canConfirm(s) { return !!(s.open && s.ticked); }
  function confirmStep(s, ev) {
    switch (ev.type) {
      case "open": return { open: true, ticked: false, fire: false };
      case "tick": return s.open ? { open: true, ticked: !!ev.value, fire: false } : confirmInitial();
      case "cancel": case "escape": return confirmInitial();
      case "confirm": return canConfirm(s) ? { open: false, ticked: false, fire: true } : { open: s.open, ticked: s.ticked, fire: false };
      default: return s;
    }
  }

  var api = { shouldFillOptions: shouldFillOptions, resetRequest: resetRequest, resetCopy: resetCopy,
              resetDoneText: resetDoneText, optionsComplete: optionsComplete, confirmInitial: confirmInitial,
              confirmStep: confirmStep, canConfirm: canConfirm, viewModel: viewModel, initial: initial, step: step,
              statusText: statusText, successMessage: successMessage, withTimeout: withTimeout, TIMEOUT_TEXT: TIMEOUT_TEXT };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGFcmLogic = api; }
})(this);
