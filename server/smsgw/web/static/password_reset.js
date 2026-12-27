// The emailed "reset your password" page (/password-reset/<token>). Opening it changes nothing; the token is POSTed only when
// the form is sent. The authenticator-code field appears when the server answers totp_required (two-factor is on).
(function () {
  "use strict";
  var SG = window.SG, M = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var token = byId("link-box").getAttribute("data-token");
  var form = byId("reset-form"), err = byId("reset-error"), codeBox = byId("reset-code");

  function problem(msg) { err.textContent = msg || ""; }
  form.recovery.addEventListener("change", function (ev) {
    form.code.setAttribute("inputmode", ev.target.checked ? "text" : "numeric");
    form.code.setAttribute("autocomplete", ev.target.checked ? "off" : "one-time-code");
    form.code.value = "";
  });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var v = M.passwordReset({ token: token, next: form.new_password.value, confirm: form.confirm_password.value,
                              code: form.code.value, recovery: form.recovery.checked, codeShown: !codeBox.hidden });
    if (v.error) { return problem(M.localMessage(v.error)); }
    problem("");
    var btn = byId("reset-submit");
    btn.disabled = true; SG.setBusy(btn, true, "Setting the new password");
    SG.api("POST", "/api/v1/auth/password-reset/complete", v.body).then(function (res) {
      btn.disabled = false; SG.setBusy(btn, false);
      if (res.ok) {
        form.reset();
        form.hidden = true;
        byId("reset-done").hidden = false;
        byId("reset-done-text").focus();
        try { window.history.replaceState(null, "", "/login"); } catch (e) { /* the one-time URL just stays */ }
        return;
      }
      var e = res.data && res.data.error;
      if (e === "totp_required") { codeBox.hidden = false; form.code.focus(); }
      if (e === "invalid_code") { form.code.value = ""; form.code.focus(); }
      problem(M.errorMessage("reset", res));
    });
  });
})();
