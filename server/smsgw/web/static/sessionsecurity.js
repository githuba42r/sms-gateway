// Account security (Task 71): "Change password" (local accounts; needs the current password and the new one twice, plus the
// authenticator code when two-factor is on; checks and messages from accountmodel.js) and "Sign out other sessions" (every
// account). Both end every OTHER browser session; this one stays.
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
    var M = window.SGAccount;
    // the code field takes an authenticator or a recovery code: the shape decides (no toggle on this form)
    var v = M.passwordChange({ current: form.current_password.value, next: form.new_password.value,
                               confirm: form.confirm_password.value, code: form.code.value, totpOn: totpOn });
    if (v.error) { return SG.flash(M.localMessage(v.error), "error"); }
    SG.api("POST", "/api/v1/account/password", v.body).then(function (r) {
      if (r.ok) {
        form.reset();
        return SG.flash("Password changed. Every other browser was signed out.", "ok");
      }
      SG.flash(M.errorMessage("password", r), "error");
    });
  });
})();
