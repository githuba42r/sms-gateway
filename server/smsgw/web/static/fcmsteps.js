// DOM-free view-model for the two setup steps on /admin/fcm: deep links built from the saved project id and the
// "You're done when ..." lines. Runs under node (tests/web/js/fcmsteps.test.js) and in the browser (window.SGFcmSteps).
(function (root) {
  "use strict";

  var PROJECT_ID = /^[a-z][a-z0-9-]{4,28}[a-z0-9]$/;
  var DASH = " — ";

  function validProjectId(id) { return typeof id === "string" && PROJECT_ID.test(id); }

  // Specific links only for a well-formed project id (it ends up in an href); otherwise the generic ones.
  function deepLinks(projectId) {
    if (validProjectId(projectId)) {
      return {
        specific: true,
        firebase: "https://console.firebase.google.com/project/" + projectId + "/settings/serviceaccounts/adminsdk",
        cloud: "https://console.cloud.google.com/iam-admin/serviceaccounts?project=" + projectId,
        fcmApi: "https://console.cloud.google.com/apis/library/fcm.googleapis.com?project=" + projectId
      };
    }
    return {
      specific: false,
      firebase: "https://console.firebase.google.com/project/_/settings/serviceaccounts/adminsdk",
      cloud: "https://console.cloud.google.com/iam-admin/serviceaccounts",
      fcmApi: "https://console.cloud.google.com/apis/library/fcm.googleapis.com"
    };
  }

  // s = GET /api/v1/admin/fcm; ctx = {validatedNow: true} right after a successful "Validate and store".
  function stepsView(s, ctx) {
    var c = ctx || {};
    var co = s && s.client_options && typeof s.client_options.projectId === "string" ? s.client_options : null;
    var coProject = co && co.projectId ? co.projectId : null;
    var saProject = s && s.configured && s.project_id ? s.project_id : null;
    // Links need a well-formed id: prefer the client options' project (what phones use), else the service account's.
    var projectId = (validProjectId(coProject) ? coProject : null) || (validProjectId(saProject) ? saProject : null)
      || coProject || saProject || null;
    var fmt = c.fmt || function (ts) { return new Date(ts * 1000).toLocaleString(); };
    var lc = s && s.configured && s.last_check ? s.last_check : null;
    var warning = coProject && saProject && coProject !== saProject
      ? "Warning: the client options say project " + coProject + " but the service account belongs to project " + saProject +
        ". Phones and the server must use the same Firebase project; check which one is right (this does not block anything)."
      : "";

    var all = !!co && ["projectId", "applicationId", "apiKey", "gcmSenderId"].every(function (k) { return typeof co[k] === "string" && co[k].trim() !== ""; });
    var step1 = all
      ? { done: true, text: "✓ Client options saved" + DASH + "project " + coProject }
      : { done: false, text: "Not done yet: load google-services.json, check the four values and press Save client options." };

    var step2;
    if (s && s.configured) {
      if (lc && lc.ok === false) {
        step2 = { done: false, failed: true, text: "✗ Google did not accept the stored key at " + fmt(lc.ts) + ": " +
          (lc.error || "check failed") + " Press Re-initialise to try again, or Reset and store a new key." };
      } else if (s.source === "file") {
        step2 = { done: true, text: "✓ Key loaded from the server's FCM_SERVICE_ACCOUNT file" + DASH + "project " + saProject };
      } else if (c.validatedNow) {
        step2 = { done: true, text: "✓ Validated" + DASH + "Google accepted the key" + DASH + "project " + saProject };
      } else {
        step2 = { done: true, text: "✓ Key stored and validated" + DASH + "project " + saProject + ". Use Re-initialise to re-check it." };
      }
    } else if (s && s.source) {
      // a key is stored (or a file configured) but no client can be built from it: never ask to upload again
      step2 = { done: false, failed: true, text: "✗ The " + (s.source === "file" ? "FCM_SERVICE_ACCOUNT file" : "stored key") + " cannot be used: " +
        (s.stored_error || "unknown error") };
    } else {
      step2 = { done: false, text: "Not done yet: paste or upload the service-account key and press Validate and store." };
    }
    if (step2.failed === undefined) { step2.failed = false; }

    var allDone = step1.done && step2.done;
    var overall = s && s.configured && step2.failed
      ? "A key is stored but the last check failed (see step 2). Press Re-initialise to try again."
      : s && s.configured
      ? "Configured: yes. Press Re-initialise to confirm Google still accepts the key (a ✓ means setup is complete). " +
        "Pairing a phone to test sending comes later, with the Android app."
      : s && s.source
      ? "A service account is " + (s.source === "file" ? "configured" : "stored") + " but cannot be used (see step 2)."
      : "Not configured yet. Complete step 1 and step 2.";
    // step 3 (Verify): the same truth as setup-status `push` (both files saved, key usable). last_check lives in memory and is
    // null after every restart, so a check is only a bonus line; only a FAILED check turns the step red.
    var failedCheck = !!(s && s.configured && lc && lc.ok === false);
    var step3;
    if (failedCheck) {
      step3 = { done: false, failed: true, text: "✗ The last check failed" + DASH + (lc.error || "check failed") + " Press Re-initialise to try again." };
    } else if (allDone && !step2.failed) {
      var when = lc && lc.ok === true ? " Last checked " + fmt(lc.ts) + "." : " Press Re-initialise to re-check.";
      step3 = { done: true, failed: false, text: "✓ Setup complete" + DASH + "key stored for project " + saProject + "." + when + " Pairing a phone comes later." };
    } else {
      step3 = { done: false, failed: false, text: "Not done yet: both files saved and the stored key accepted by Google." };
    }
    return { step1: step1, step2: step2, step3: step3, allDone: allDone, overall: overall, projectId: projectId, warning: warning, links: deepLinks(projectId) };
  }

  // The wizard stepper's status per step (same {kind, state} shape as GET /api/v1/admin/setup-status items).
  function wizardStatuses(v) {
    return [v.step1, v.step2, v.step3].map(function (x) { return { kind: "required", state: x.done ? "complete" : "todo" }; });
  }

  var api = { validProjectId: validProjectId, deepLinks: deepLinks, stepsView: stepsView, wizardStatuses: wizardStatuses };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGFcmSteps = api; }
})(this);
