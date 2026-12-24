(function () {
  "use strict";
  var SG = window.SG, L = window.SGFcmLogic, G = window.SGGoogleServices, ST = window.SGFcmSteps, OPTS = ["projectId", "applicationId", "apiKey", "gcmSenderId"];
  var CLIENT_TIMEOUT_MS = 30000;
  var $ = function (id) { return document.getElementById(id); };

  // One inline status region per form: state machine in fcmlogic.js, DOM here.
  function Status(prefix, buttons) {
    var state = L.initial();
    function paint() {
      var box = $(prefix + "-status");
      $(prefix + "-status-text").textContent = L.statusText(state);
      $(prefix + "-spin").hidden = state.phase !== "validating";
      box.className = "inline-status" + (state.phase === "ok" ? " ok" : state.phase === "error" ? " error" : "");
      buttons.forEach(function (id) { $(id).disabled = state.busy || $(id).dataset.locked === "1"; });
      if (state.phase !== "idle" && box.scrollIntoView) { box.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    }
    return {
      dispatch: function (ev) { state = L.step(state, ev); paint(); },
      busy: function () { return state.busy; },
      refresh: paint
    };
  }
  var saStatus = Status("sa", ["sa-submit", "sa-reinit", "sa-reset"]);
  var optsStatus = Status("opts", ["opts-submit"]);

  // Sends the request under a client-side timeout and reports through the status region and the top flash.
  function run(status, what, request, onOk, onFail) {
    if (status.busy()) { return; }
    status.dispatch({ type: "start", what: what });
    L.withTimeout(request(), CLIENT_TIMEOUT_MS).then(function (res) {
      if (res.timedOut) {
        status.dispatch({ type: "timeout" });
        return SG.flash(L.TIMEOUT_TEXT);
      }
      if (!res.ok) {
        var t = SG.errorText(res);
        status.dispatch({ type: "failure", message: t });
        if (onFail) { onFail(res); }
        return SG.flash(t);
      }
      var msg = onOk(res.data);
      status.dispatch({ type: "success", message: msg });
      SG.flash(msg, "ok");
    });
  }

  var validatedNow = false;   // true right after "Validate and store" succeeded in this page view

  // The two "You're done when ..." lines, the overall status and the project-specific console links. The links are
  // only ever built from a project id that passed the strict pattern in fcmsteps.js.
  var WHEN = {};   // the static "You're done when ..." sentences from the page, shown until a step is done
  ["step1-done", "step2-done"].forEach(function (id) { WHEN[id] = $(id).textContent; });
  function renderSteps(s) {
    var v = ST.stepsView(s, { validatedNow: validatedNow });
    [["step1-done", v.step1], ["step2-done", v.step2]].forEach(function (p) {
      $(p[0]).textContent = p[1].done ? p[1].text : WHEN[p[0]];
      $(p[0]).className = "done-when" + (p[1].done ? " ok" : "");
    });
    $("overall-status").textContent = v.overall;
    $("overall-status").className = "status-line" + (v.allDone ? " ok" : "");
    $("lnk-firebase").href = v.links.firebase;
    $("lnk-cloud").href = v.links.cloud;
    $("lnk-fcmapi").href = v.links.fcmApi;
    $("step2-links-note").hidden = v.links.specific;
  }

  function render(s) {
    var v = L.viewModel(s, function (ts) { return SG.fmtTime(ts); });
    $("fcm-configured").textContent = s.configured ? "yes" : "no";
    $("fcm-project").textContent = s.project_id || "-";
    $("fcm-source").textContent = s.source ? "(from " + s.source + ")" : "";
    $("sa-edit").hidden = !v.showUpload;
    $("sa-done").hidden = !v.configured;
    $("sa-summary").value = v.summary;
    $("sa-reinit").hidden = !v.showReinit;
    $("sa-reset").hidden = !v.showReset;
    $("sa-reset").dataset.locked = v.resetDisabled ? "1" : "0";
    $("sa-reset").disabled = v.resetDisabled;
    $("sa-reset-note").hidden = !v.resetNote;
    $("sa-reset-note").textContent = v.resetNote;
    if (v.configured) { $("sa-text").value = ""; $("sa-file").value = ""; }   // never keep the secret in the page
    var f = $("opts-form");
    OPTS.forEach(function (k) { f[k].value = (s.client_options && s.client_options[k]) || ""; });
    renderSteps(s);
    saStatus.refresh();
  }

  SG.api("GET", "/api/v1/admin/fcm").then(function (r) { if (r.ok) { render(r.data); } });

  $("sa-file").addEventListener("change", function (e) {
    var file = e.target.files[0];
    if (!file) { return; }
    file.text().then(function (t) { $("sa-text").value = t; },
      function () { SG.flash("Could not read that file."); });
  });

  $("sa-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var text = $("sa-text").value;
    if (!text.trim()) {
      saStatus.dispatch({ type: "failure", message: "Paste the service-account JSON or choose the file first." });
      return;
    }
    $("sa-use-gs").hidden = true;
    run(saStatus, "Validating with Google", function () {
      return SG.api("PUT", "/api/v1/admin/fcm", { service_account: text });
    }, function (data) {
      validatedNow = true;
      render(data);
      return L.successMessage(data.project_id, true);
    }, function (res) {
      // The pasted text is google-services.json: offer to reuse it client-side for Client options.
      $("sa-use-gs").hidden = !(res.data && res.data.error === "wrong_file_google_services");
    });
  });

  // Load from google-services.json: parsed here (gsjson.js); only the four public values reach the form fields.
  function gsStatus(ok, text) {
    $("gs-status").className = "inline-status" + (ok ? " ok" : " error");
    $("gs-status-text").textContent = (ok ? "\u2713 " : "") + text;
  }
  function applyGoogleServices(text) {
    var r = G.parse(text);
    if (!r.ok) { gsStatus(false, r.message); return false; }
    var f = $("opts-form");
    OPTS.forEach(function (k) { f[k].value = r.options[k]; });
    gsStatus(true, G.successText(r.options, r.warning));
    return true;
  }
  $("gs-file").addEventListener("change", function (e) {
    var file = e.target.files[0];
    if (!file) { return; }
    if (!G.checkSize(file.size)) { gsStatus(false, G.parse("x".repeat(G.MAX_BYTES + 1)).message); return; }
    file.text().then(function (t) { $("gs-text").value = ""; applyGoogleServices(t); },
      function () { gsStatus(false, "Could not read that file."); });
  });
  $("gs-apply").addEventListener("click", function () { applyGoogleServices($("gs-text").value); });
  $("sa-use-gs").addEventListener("click", function () {
    var text = $("sa-text").value;
    if (applyGoogleServices(text)) {
      $("sa-text").value = ""; $("sa-file").value = ""; $("sa-use-gs").hidden = true;
      saStatus.dispatch({ type: "success", message: "Moved to Client options below: review the four values and press Save client options." });
      $("gs-status").scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  });

  $("sa-reinit").addEventListener("click", function () {
    run(saStatus, "Re-initialising: validating the stored key with Google", function () {
      return SG.api("POST", "/api/v1/admin/fcm/reinit");
    }, function (data) { return L.successMessage(data.project_id, false); });
  });

  $("sa-reset").addEventListener("click", function () {
    if (!window.confirm("Reset: delete the stored Firebase service account? Sending will stop working until you configure Firebase again.")) { return; }
    var clear = window.confirm("Also clear the client options (projectId, applicationId, apiKey, gcmSenderId)?\n\nOK = clear them too. Cancel = keep them.");
    run(saStatus, "Resetting", function () {
      return SG.api("DELETE", "/api/v1/admin/fcm" + (clear ? "" : "?keep_client_options=1"));
    }, function (data) {
      validatedNow = false;
      render(data);
      return data.configured
        ? "Stored key removed, but push is still configured from the FCM_SERVICE_ACCOUNT file."
        : "Service account removed" + (clear ? " and client options cleared" : " (client options kept)") +
          ". Paste or upload a new key to configure Firebase again.";
    });
  });

  $("opts-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var o = {};
    OPTS.forEach(function (k) { o[k] = ev.target[k].value.trim(); });
    run(optsStatus, "Saving client options", function () {
      return SG.api("PUT", "/api/v1/admin/fcm", { client_options: o });
    }, function (data) {
      render(data);
      return "Client options saved. New pairing QR codes include them.";
    });
  });

  $("fcm-remove").addEventListener("click", function () {
    if (!window.confirm("Remove the stored Firebase service account and client options? Sending will stop working until you configure Firebase again.")) { return; }
    SG.api("DELETE", "/api/v1/admin/fcm").then(function (res) {
      if (!res.ok) { return SG.flash(SG.errorText(res)); }
      render(res.data);
      SG.flash(res.data.configured
        ? "Stored configuration removed. Push is still configured from the FCM_SERVICE_ACCOUNT file; unset it and restart to disable push."
        : "Firebase configuration removed. Sending now returns 503 push_unavailable.", "ok");
    });
  });
})();
