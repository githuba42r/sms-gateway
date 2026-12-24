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
      buttons.forEach(function (id) { var b = $(id); b.disabled = state.busy || b.dataset.locked === "1"; SG.setBusy(b, state.busy); });   // spinner + aria-busy; the words are in the live status above
      if (state.phase !== "idle" && box.scrollIntoView) { box.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    }
    return {
      dispatch: function (ev) { state = L.step(state, ev); paint(); },
      busy: function () { return state.busy; },
      refresh: paint
    };
  }
  var saStatus = Status("sa", ["sa-submit"]);
  var verifyStatus = Status("verify", ["sa-reinit"]);       // step 3 has its own status line next to Re-initialise
  var optsStatus = Status("opts", ["opts-submit"]);

  // Sends the request under a client-side timeout and reports through the status region and the top flash.
  function run(status, what, request, onOk, onFail, settled) {
    if (status.busy()) { return; }
    status.dispatch({ type: "start", what: what });
    L.withTimeout(request(), CLIENT_TIMEOUT_MS).then(function (res) {
      if (res.timedOut) {
        status.dispatch({ type: "timeout" });
        if (settled) { settled(); }
        return SG.flash(L.TIMEOUT_TEXT);
      }
      if (!res.ok) {
        var t = SG.errorText(res);
        status.dispatch({ type: "failure", message: t });
        if (onFail) { onFail(res); }
        if (settled) { settled(); }
        return SG.flash(t);
      }
      var msg = onOk(res.data);
      status.dispatch({ type: "success", message: msg });
      if (settled) { settled(); }
      SG.flash(msg, "ok");
    });
  }

  var validatedNow = false;   // true right after "Validate and store" succeeded in this page view

  // The two "You're done when ..." lines, the overall status and the project-specific console links. The links are
  // only ever built from a project id that passed the strict pattern in fcmsteps.js.
  var WHEN = {};   // the static "You're done when ..." sentences from the page, shown until a step is done
  ["step1-done", "step2-done", "step3-done"].forEach(function (id) { WHEN[id] = $(id).textContent; });
  function renderSteps(s) {
    var v = ST.stepsView(s, { validatedNow: validatedNow, fmt: function (ts) { return SG.fmtTime(ts); } });
    [["step1-done", v.step1], ["step2-done", v.step2], ["step3-done", v.step3]].forEach(function (p) {
      $(p[0]).textContent = p[1].done || p[1].failed ? p[1].text : WHEN[p[0]];
      $(p[0]).className = "done-when" + (p[1].done ? " ok" : p[1].failed ? " error" : "");
    });
    $("project-warning").textContent = v.warning;
    $("project-warning").hidden = !v.warning;
    $("overall-status").textContent = v.overall;
    $("overall-status").className = "status-line" + (v.allDone ? " ok" : "");
    $("lnk-firebase").href = v.links.firebase;
    $("lnk-cloud").href = v.links.cloud;
    $("lnk-fcmapi").href = v.links.fcmApi;
    $("step2-links-note").hidden = v.links.specific;
    // the stepper icons: same data as the lines above (required steps: tick when done, cross while to do); the first batch
    // also lets the wizard open the first step that is not complete
    var wiz = window.SGWizards && window.SGWizards.fcm;
    if (wiz) { ST.wizardStatuses(v).forEach(function (st, i) { wiz.setStatus(i, st); }); wiz.settle(); }
  }

  // reason: why the page is refreshing; only "load", "optionsSaved" and "resetCleared" may overwrite the Step 1 fields.
  function render(s, reason) {
    var v = L.viewModel(s, function (ts) { return SG.fmtTime(ts); });
    $("fcm-configured").textContent = s.configured ? "yes" : (v.unusable ? "no (stored key cannot be used)" : "no");
    $("fcm-project").textContent = s.project_id || "-";
    $("fcm-source").textContent = s.source ? "(from " + s.source + ")" : "";
    $("sa-edit").hidden = !v.showUpload;
    $("sa-howto").hidden = !v.showHowTo;
    $("sa-done").hidden = !v.showReinit;
    $("sa-error").textContent = v.error;
    $("sa-error").hidden = !v.error;
    $("sa-summary").value = v.summary;
    $("sa-reinit").hidden = !v.showReinit;
    $("sa-reset-box").hidden = !v.showReset;
    $("sa-reset-open").dataset.locked = v.resetDisabled ? "1" : "0";
    $("sa-reset-open").disabled = v.resetDisabled;
    $("sa-reset-note").hidden = !v.resetNote;
    $("sa-reset-note").textContent = v.resetNote;
    if (v.resetDisabled) { saReset.close(); }
    if (!v.showUpload) { $("sa-text").value = ""; $("sa-file").value = ""; }   // never keep the secret in the page
    // client options: read-only view once all four are saved, otherwise the loader and the inputs
    $("opts-edit").hidden = !v.options.showEdit;
    $("opts-view").hidden = !v.options.showView;
    $("opts-reset-box").hidden = !v.options.showReset;
    OPTS.forEach(function (k) { $("ov-" + k).textContent = ""; });
    v.options.rows.forEach(function (r) { $("ov-" + r.label).textContent = r.value; });
    if (v.options.showView) {
      $("gs-text").value = ""; $("gs-file").value = ""; gsFileText = null;
      $("gs-status").className = "inline-status"; $("gs-status-text").textContent = "";
    } else { optsReset.close(); }
    if (L.shouldFillOptions(reason)) {
      var f = $("opts-form");
      OPTS.forEach(function (k) { f[k].value = (s.client_options && s.client_options[k]) || ""; });
    }
    renderSteps(s);
    saStatus.refresh();
    verifyStatus.refresh();
    optsStatus.refresh();
  }

  function refreshStatus() {
    return SG.api("GET", "/api/v1/admin/fcm").then(function (r) { if (r.ok) { render(r.data, "statusRefresh"); } });
  }
  SG.api("GET", "/api/v1/admin/fcm").then(function (r) { if (r.ok) { render(r.data, "load"); } });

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
      render(data, "keyValidated");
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
  var gsFileText = null;      // text of the google-services.json file chosen last (never sent anywhere)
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
    if (!G.checkSize(file.size)) { gsFileText = null; gsStatus(false, G.TOO_LARGE_MESSAGE); return; }
    file.text().then(function (t) { gsFileText = t; $("gs-text").value = ""; applyGoogleServices(t); },
      function () { gsFileText = null; gsStatus(false, "Could not read that file."); });
  });
  // Choosing a file loads it at once and empties the paste box, so the button re-reads that file when the box is empty.
  $("gs-apply").addEventListener("click", function () {
    var pick = G.chooseSource($("gs-text").value, gsFileText);
    applyGoogleServices(pick.text);
  });
  $("sa-use-gs").addEventListener("click", function () {
    var text = $("sa-text").value;
    if (applyGoogleServices(text)) {
      $("sa-text").value = ""; $("sa-file").value = ""; $("sa-use-gs").hidden = true;
      saStatus.dispatch({ type: "success", message: "Moved to Client options below: review the four values and press Save client options." });
      $("gs-status").scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  });

  $("sa-reinit").addEventListener("click", function () {
    run(verifyStatus, "Re-initialising: validating the stored key with Google", function () {
      return SG.api("POST", "/api/v1/admin/fcm/reinit");
    }, function (data) {
      validatedNow = true;
      refreshStatus();
      return L.successMessage(data.project_id, false);
    }, function () {
      validatedNow = false;
      refreshStatus();        // GET now carries last_check {ok:false}: Step 2 turns red instead of staying green
    });
  });

  // Reset: one deliberate, in-page confirmation per file (no browser dialog). The state machine is in fcmlogic.js; the
  // confirm button stays disabled until "I understand" is ticked, Cancel and Escape abort, focus moves to the panel.
  function ResetControl(prefix, target, status, onDone) {
    var copy = L.resetCopy(target), state = L.confirmInitial();
    var open = $(prefix + "-reset-open"), panel = $(prefix + "-reset-panel"), ack = $(prefix + "-reset-ack"),
        confirm = $(prefix + "-reset-confirm"), cancel = $(prefix + "-reset-cancel");
    $(prefix + "-reset-title").textContent = copy.title;
    var list = $(prefix + "-reset-deletes");
    copy.deletes.forEach(function (t) { var li = document.createElement("li"); li.textContent = t; list.appendChild(li); });
    $(prefix + "-reset-consequence").textContent = copy.consequence;
    $(prefix + "-reset-ack-text").textContent = copy.ack;
    // the final red confirm keeps icon + a short visible word (allow-listed); the words come from the panel copy
    $(prefix + "-reset-confirm").querySelector(".btn-text").textContent = copy.confirmLabel;
    SG.setIcon(confirm, "trash", copy.confirmLabel);
    function paint() { panel.hidden = !state.open; ack.checked = state.ticked; confirm.disabled = !L.canConfirm(state); }
    function dispatch(ev) { state = L.confirmStep(state, ev); paint(); return state; }
    open.addEventListener("click", function () {
      resets.forEach(function (r) { if (r !== ctl) { r.close(); } });      // only one Reset panel open at a time
      dispatch({ type: "open" }); panel.focus();
    });
    ack.addEventListener("change", function () { dispatch({ type: "tick", value: ack.checked }); });
    cancel.addEventListener("click", function () { dispatch({ type: "cancel" }); open.focus(); });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && state.open) { dispatch({ type: "escape" }); open.focus(); }
    });
    confirm.addEventListener("click", function () {
      if (!dispatch({ type: "confirm" }).fire) { return; }
      var req = L.resetRequest(target);
      // the button that was just pressed is hidden by a successful reset: when the request has settled (and the page has
      // been re-rendered) move focus to the always-visible status line so the result is announced and focus is not lost
      run(status, "Resetting", function () { return SG.api(req.method, req.path, req.body); }, onDone, null, function () {
        var line = $(prefix + "-status"); line.setAttribute("tabindex", "-1"); line.focus();
      });
    });
    paint();
    var ctl = { close: function () { if (state.open) { dispatch({ type: "cancel" }); } } };
    resets.push(ctl);
    return ctl;
  }
  var resets = [];
  var saReset = ResetControl("sa", "sa", saStatus, function (data) {
    validatedNow = false;
    render(data, "keyReset");
    return L.resetDoneText("sa", data.configured);
  });
  var optsReset = ResetControl("opts", "opts", optsStatus, function (data) {
    render(data, "optionsReset");
    return L.resetDoneText("opts", data.configured);
  });

  $("opts-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var o = {};
    OPTS.forEach(function (k) { o[k] = ev.target[k].value.trim(); });
    run(optsStatus, "Saving client options", function () {
      return SG.api("PUT", "/api/v1/admin/fcm", { client_options: o });
    }, function (data) {
      render(data, "optionsSaved");
      return "Client options saved. New pairing QR codes include them.";
    });
  });

})();
