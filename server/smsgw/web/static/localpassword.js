// "Remove the local password": back to Google sign-in only (POST /api/v1/account/password/remove), on the Account security page
// and in the account settings window. The section exists only for a non-admin account with a linked Google account.
(function () {
  "use strict";
  var SG = window.SG, M = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var open = byId("lp-open"), form = byId("lp-form");
  if (!open || !form) { return; }
  var status = byId("lp-status"), totpOn = false, byEmail = form.getAttribute("data-by-email") === "1";
  function say(msg, warn) { status.textContent = msg || ""; status.classList.toggle("is-warn", !!warn); if (msg) { SG.flash(msg, warn ? "error" : "ok"); } }
  function err(msg) { form.querySelector(".form-error").textContent = msg || ""; }
  function close() { form.reset(); err(""); form.hidden = true; open.focus(); }
  if (!byEmail) {                      // the password and code are asked only when no emailed link confirms the change
    SG.api("GET", "/api/v1/account/security").then(function (r) {
      if (r.ok && r.data) { totpOn = !!r.data.totp_enabled; byId("lp-code-label").hidden = !totpOn; }
    });
  }
  open.addEventListener("click", function () { say(""); form.hidden = false; byId("lp-title").focus(); });
  byId("lp-cancel").addEventListener("click", close);
  form.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { ev.stopPropagation(); close(); } });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var body = byEmail ? {} : { current_password: form.current_password.value };
    if (!byEmail && totpOn && form.code.value.trim()) { body[/^\d{6}$/.test(form.code.value.replace(/\s/g, "")) ? "code" : "recovery_code"] = form.code.value.replace(/\s/g, ""); }
    var b = byId("lp-confirm");
    b.disabled = true; SG.setBusy(b, true, "Removing the local password");
    SG.api("POST", "/api/v1/account/password/remove", body).then(function (r) {
      b.disabled = false; SG.setBusy(b, false);
      form.reset();
      if (!r.ok) { return err(M.errorMessage("password", r)); }
      form.hidden = true;
      M.report(status, M.outcome("password-removed", r), SG.flash);       // 202: Pending (link sent), else Saved
      if (r.status === 202) { return; }
      if (window.SGSettingsModal) { window.SGSettingsModal.open(); } else { window.location.reload(); }
    });
  });
})();
