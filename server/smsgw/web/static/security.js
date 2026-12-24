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

  function showCodes(codes) {
    byId("codes").textContent = codes.join("\n");
    byId("codes-box").hidden = false;
  }

  byId("enrol-begin").addEventListener("click", function () {
    SG.api("POST", "/api/v1/account/totp/begin", {}).then(function (r) {
      if (!r.ok) { return SG.flash(SG.errorText(r)); }
      byId("totp-secret").textContent = r.data.secret;
      try { window.SGQr.draw(byId("qr"), r.data.otpauth_uri); }
      catch (e) { SG.flash("QR rendering failed; type the secret into your app."); }
      byId("enrol-start").hidden = true;
      byId("enrol-box").hidden = false;
    });
  });

  byId("confirm-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    SG.api("POST", "/api/v1/account/totp/confirm", { code: f.code.value }).then(function (r) {
      if (!r.ok) { return SG.flash("That code was not accepted: " + SG.errorText(r)); }
      f.reset();
      byId("totp-secret").textContent = "";
      SG.clear(byId("qr"));
      byId("enrol-box").hidden = true;
      SG.flash("Two-factor authentication is on.", "ok");
      showCodes(r.data.recovery_codes);
      load();
    });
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
  byId("manage-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, which = action;
    action = null;
    if (!which) { return; }
    if (which === "disable" && !window.confirm("Turn off two-factor authentication for this account?")) { return; }
    var body = { password: f.password.value };
    // explicit toggle, like the login page: never guess from the shape of the input
    if (f.recovery.checked) { body.recovery_code = f.code.value; } else { body.code = f.code.value.replace(/\s+/g, ""); }
    var path = which === "disable" ? "/api/v1/account/totp/disable" : "/api/v1/account/totp/recovery-codes";
    SG.api("POST", path, body).then(function (r) {
      if (!r.ok) { return SG.flash("Not done: " + SG.errorText(r)); }
      f.reset();
      if (which === "disable") { SG.flash("Two-factor authentication is off.", "ok"); }
      else { SG.flash("New recovery codes generated; the old ones no longer work.", "ok"); showCodes(r.data.recovery_codes); }
      load();
    });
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
      byId("email-code-label").hidden = !codeNeeded;
    });
  }
  byId("email-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, body = { new_email: f.new_email.value.trim(), password: f.password.value };
    if (codeNeeded) { body.code = f.code.value.replace(/\s+/g, ""); }
    SG.api("POST", "/api/v1/account/email", body).then(function (r) {
      if (!r.ok) { return SG.flash("Not sent: " + SG.errorText(r)); }
      f.reset();
      SG.flash((r.data && r.data.message) || "Verification link sent.", "ok");
    });
  });
  loadEmail();
  load();
})();
