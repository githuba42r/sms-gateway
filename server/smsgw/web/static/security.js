(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }

  var gate = window.SGSetupGate.create(), gateChecked = false;
  function renderGate() {
    var st = gate.state();
    byId("setup-gate").hidden = !(st === "forced" || st === "confirm");
    byId("gate-skip").hidden = st !== "forced";
    byId("gate-confirm").hidden = st !== "confirm";
  }
  byId("gate-skip").addEventListener("click", function () { gate.skip(); renderGate(); });
  byId("gate-back").addEventListener("click", function () { gate.back(); renderGate(); });
  byId("gate-confirm-skip").addEventListener("click", function () { gate.confirmSkip(); renderGate(); });

  function load() {
    return SG.api("GET", "/api/v1/account/security").then(function (r) {
      if (!r.ok) { return; }
      var d = r.data;
      if (!gateChecked) {                          // arrived from the email recovery link: force the new-authenticator screen
        gateChecked = true;
        if (window.SGSetupGate.wantsForcedSetup(window.location.search, d)) {
          byId("setup-gate").hidden = false;
          renderGate();
          byId("enrol-begin").click();
        } else { gate.enrolled(); }
      }
      if (d.totp_enabled) { gate.enrolled(); renderGate(); }
      byId("sec-state").textContent = d.totp_enabled ? "on" : "off";
      byId("sec-remaining").textContent = d.totp_enabled ? "(" + d.recovery_codes_remaining + " recovery codes left)" : "";
      byId("enrol-start").hidden = d.totp_enabled;
      byId("manage").hidden = !d.totp_enabled;
      if (d.totp_enabled) { byId("enrol-box").hidden = true; }
    });
  }

  var M = window.SGAccount, tfStatus = byId("tf-status"), manageStatus = byId("manage-status"), emailStatus = byId("email-status");
  function endEnrolment() {
    byId("confirm-form").reset();
    byId("totp-secret").textContent = "";
    SG.clear(byId("qr"));
    byId("enrol-box").hidden = true;
  }

  function showCodes(codes) {
    byId("codes").textContent = codes.join("\n");
    byId("codes-box").hidden = false;
  }

  // begin / confirm / disable / regenerate: the shared flow (totpflow.js, also used by the account dialog)
  var flow = window.SGTotpFlow.create({
    api: SG.api,
    ui: {
      enrolStarted: function (secret, uri) {
        byId("totp-secret").textContent = secret;
        try { window.SGQr.draw(byId("qr"), uri); }
        catch (e) { SG.flash("QR rendering failed; type the secret into your app."); }
        byId("enrol-start").hidden = true;
        byId("enrol-box").hidden = false;
      },
      activated: function (codes) {
        endEnrolment();
        M.report(tfStatus, M.outcome("two-factor-on", { status: 200, data: {} }), SG.flash);
        showCodes(codes);
        load();
      },
      pending: function (d, op) {             // a confirmation link was emailed: nothing changed yet
        if (op === "disable") {
          M.report(manageStatus, M.outcome("two-factor-off", { status: 202, data: d }), SG.flash);
          return;
        }
        endEnrolment();                       // turning on: the enrolment secret is gone from the page
        byId("enrol-start").hidden = false;
        M.report(tfStatus, M.outcome("two-factor-on", { status: 202, data: d }), SG.flash);
      },
      disabled: function () {
        byId("manage-form").reset();
        M.report(manageStatus, M.outcome("two-factor-off", { status: 200, data: {} }), SG.flash);
        load();
      },
      regenerated: function (codes) {
        byId("manage-form").reset();
        M.report(manageStatus, M.outcome("recovery-codes", { status: 200, data: {} }), SG.flash);
        showCodes(codes);
        load();
      },
      failed: function (op, r) {
        if (op === "confirm") { return SG.flash("That code was not accepted: " + SG.errorText(r)); }
        SG.flash(op === "begin" ? SG.errorText(r) : "Not done: " + SG.errorText(r));
      }
    }
  });

  byId("enrol-begin").addEventListener("click", function () { M.report(tfStatus, null); flow.begin(); });

  byId("confirm-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    M.report(tfStatus, null);
    flow.confirm(ev.target.code.value);
  });

  byId("codes-copy").addEventListener("click", function (ev) { SG.copyText(byId("codes").textContent, ev.currentTarget); });
  byId("codes-done").addEventListener("click", function () {
    byId("codes").textContent = "";
    byId("codes-box").hidden = true;
  });

  var action = null;
  byId("manage-form").addEventListener("click", function (ev) {
    var a = ev.target && ev.target.getAttribute && ev.target.getAttribute("data-action");
    if (a) { action = a; }
  });
  var off = byId("disable-2fa");
  if (off && !byId("manage-form").contains(off)) {      // confirmed by an emailed link: no password or code
    off.addEventListener("click", function () {
      if (!window.confirm("Turn off two-factor authentication for this account? A confirmation link is emailed to you.")) { return; }
      M.report(manageStatus, null);
      flow.disable();
    });
  }
  byId("manage-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, which = action;
    action = null;
    if (!which) { return; }
    M.report(manageStatus, null);
    if (which === "disable" && !window.confirm("Turn off two-factor authentication for this account?")) { return; }
    // explicit toggle, like the login page: never guess from the shape of the input
    if (which === "disable") { flow.disable(f.password.value, f.code.value, f.recovery.checked); }
    else { flow.regenerate(f.password.value, f.code.value, f.recovery.checked); }
  });

  // ---- account email ----
  var codeNeeded = false;
  function loadEmail() {
    SG.api("GET", "/api/v1/account/email").then(function (r) {
      if (!r.ok) { return; }
      byId("email-current").textContent = r.data.email || "none";
      byId("email-state").textContent = r.data.email ? (r.data.email_verified ? "(verified)" : "(not verified)") : "";
      byId("email-form").hidden = !r.data.can_verify;
      if (!r.data.can_verify) {
        byId("email-note").textContent = "This server cannot send email, so the address cannot be changed or verified here.";
      }
    });
    SG.api("GET", "/api/v1/account/security").then(function (r) {
      codeNeeded = !!(r.ok && r.data.totp_enabled);
      if (byId("email-code-label")) { byId("email-code-label").hidden = !codeNeeded; }
    });
  }
  byId("email-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, byEmail = f.getAttribute("data-by-email") === "1";
    var v = window.SGAccount.emailChange({ email: f.new_email.value, password: f.password ? f.password.value : "",
                                           code: f.code ? f.code.value : "", recovery: false, totpOn: codeNeeded, byEmail: byEmail });
    if (v.error) { return SG.flash(window.SGAccount.localMessage(v.error)); }
    M.report(emailStatus, null);
    SG.api("POST", "/api/v1/account/email", v.body).then(function (r) {
      if (!r.ok) { return SG.flash("Not sent: " + SG.errorText(r)); }
      f.reset();
      // always a 202: the current address stays until the link sent to the NEW one is used (it lives 8 hours)
      M.report(emailStatus, M.outcome("email", r), SG.flash);
    });
  });
  loadEmail();
  load();
})();
