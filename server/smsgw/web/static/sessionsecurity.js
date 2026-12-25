// Account security (Task 71): "Change password" (local accounts; needs the current password, plus the authenticator code when
// two-factor is on) and "Sign out other sessions" (every account). Both end every OTHER browser session; this one stays.
(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }

  var revoke = byId("sessions-revoke");
  if (revoke) {
    revoke.addEventListener("click", function () {
      revoke.disabled = true;
      SG.api("POST", "/api/v1/account/sessions/revoke", {}).then(function (r) {
        revoke.disabled = false;
        SG.flash(r.ok ? "Every other browser was signed out." : SG.errorText(r), r.ok ? "ok" : "error");
      });
    });
  }

  var form = byId("password-form");
  if (!form) { return; }
  var totpOn = false;
  SG.api("GET", "/api/v1/account/security").then(function (r) {
    totpOn = !!(r.ok && r.data && r.data.totp_enabled);
    byId("password-code-label").hidden = !totpOn;
  });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var b = { current_password: form.current_password.value, new_password: form.new_password.value };
    var code = form.code.value.replace(/\s+/g, "");
    if (totpOn && code) { b[/^\d{6}$/.test(code) ? "code" : "recovery_code"] = code; }
    SG.api("POST", "/api/v1/account/password", b).then(function (r) {
      if (r.ok) {
        form.current_password.value = ""; form.new_password.value = ""; form.code.value = "";
        return SG.flash("Password changed. Every other browser was signed out.", "ok");
      }
      var e = r.data && r.data.error;
      SG.flash(e === "invalid_credentials" ? "Current password or code not accepted."
        : e === "invalid_password" ? ((r.data && r.data.detail) || "The new password is not allowed.")
        : SG.errorText(r), "error");
    });
  });
})();
