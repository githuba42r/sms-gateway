(function () {
  "use strict";
  var SG = window.SG, L = window.SGFcmLogic, OPTS = ["projectId", "applicationId", "apiKey", "gcmSenderId"];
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
  function run(status, what, request, onOk) {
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
        return SG.flash(t);
      }
      var msg = onOk(res.data);
      status.dispatch({ type: "success", message: msg });
      SG.flash(msg, "ok");
    });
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
    run(saStatus, "Validating with Google", function () {
      return SG.api("PUT", "/api/v1/admin/fcm", { service_account: text });
    }, function (data) {
      render(data);
      return L.successMessage(data.project_id, true);
    });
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
