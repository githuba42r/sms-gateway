// Account security: the "Phone sign-in" card (spec §4.2). The mobile number is changed with the password (+ the authenticator
// code when two-factor is on); the counts come from GET /api/v1/account/mobile (no number of a SIM is ever shown).
(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var form = byId("mobile-form");
  if (!form) { return; }
  var totpOn = false;

  function render(d) {
    byId("mobile-current").textContent = d.mobile || "none";
    var p = d.phone_signin || {};
    byId("phone-signin-state").textContent = p.enabled ? "Phone sign-in is offered on the login page of this server."
      : "Phone sign-in is not switched on for this server yet (an administrator turns it on). You can already add your number.";
    byId("sim-count").textContent = String(p.sim_numbers_known || 0);
    var list = byId("approving-list");
    SG.clear(list);
    (p.approving_devices || []).forEach(function (dv) { list.appendChild(SG.el("li", { text: dv.name })); });
    byId("approving-none").hidden = (p.approving_devices || []).length > 0;
  }
  function load() {
    Promise.all([SG.api("GET", "/api/v1/account/mobile"), SG.api("GET", "/api/v1/account/security")]).then(function (r) {
      if (r[0].ok && r[0].data) { render(r[0].data); }
      totpOn = !!(r[1].ok && r[1].data && r[1].data.totp_enabled);
      byId("mobile-code-label").hidden = !totpOn;
    });
  }
  function body(withMobile) {
    var b = { password: form.password.value };
    if (withMobile) { b.mobile = form.mobile.value.trim(); }
    if (totpOn && form.code.value.trim()) { b.code = form.code.value.replace(/\s+/g, ""); }
    return b;
  }
  function after(r, okMsg) {
    if (r.ok) {
      form.password.value = ""; form.code.value = "";
      if (r.data) { render(r.data); }
      return SG.flash(okMsg, "ok");
    }
    var e = r.data && r.data.error;
    SG.flash(e === "number_registered_elsewhere" ? "This phone number is already registered on another account. Contact the server administrator."
      : e === "invalid" ? "Enter a valid mobile number." : e === "invalid_credentials" ? "Password or code not accepted."
      : SG.errorText(r), "error");
  }
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    SG.api("PUT", "/api/v1/account/mobile", body(true)).then(function (r) { after(r, "Mobile number saved."); });
  });
  byId("mobile-remove").addEventListener("click", function () {
    if (!form.password.value) { SG.flash("Enter your password to remove the number.", "error"); form.password.focus(); return; }
    SG.api("DELETE", "/api/v1/account/mobile", body(false)).then(function (r) { after(r, "Mobile number removed."); });
  });
  load();
})();
