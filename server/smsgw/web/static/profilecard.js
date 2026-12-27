// The "Name" card of the Account security page (and of the account settings window): display name and username
// (PUT /api/v1/account/profile; request bodies, checks and messages from accountmodel.js).
(function () {
  "use strict";
  var SG = window.SG, M = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var form = byId("profile-form"), codeBox = byId("profile-code");
  if (!form) { return; }
  var current = { display_name: form.display_name.value, username: form.username.value }, hasPassword = form.getAttribute("data-has-password") === "1";
  var byEmail = form.getAttribute("data-by-email") === "1";       // confirmed by an emailed link: no password, no code
  var totpOn = false;
  var status = byId("profile-status");
  function err(msg) { form.querySelector(".form-error").textContent = msg || ""; }
  function sync() { if (codeBox) { codeBox.hidden = !(totpOn && form.username.value.trim() !== current.username); } }
  if (!byEmail) { SG.api("GET", "/api/v1/account/security").then(function (r) { if (r.ok && r.data) { totpOn = !!r.data.totp_enabled; sync(); } }); }
  form.username.addEventListener("input", sync);
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var v = M.profileChange({ displayName: form.display_name.value, username: form.username.value, current: current,
                              password: form.password ? form.password.value : "", code: form.code ? form.code.value : "",
                              recovery: form.recovery ? form.recovery.checked : false, hasPassword: hasPassword, totpOn: totpOn,
                              byEmail: byEmail });
    if (v.error) { return err(M.localMessage(v.error)); }
    if (v.none) { return SG.flash("Nothing to change.", "ok"); }
    err(""); M.report(status, null);
    var b = byId("profile-save");
    b.disabled = true; SG.setBusy(b, true, "Saving your name");
    SG.api("PUT", "/api/v1/account/profile", v.body).then(function (r) {
      b.disabled = false; SG.setBusy(b, false);
      if (!r.ok) { return err(M.errorMessage("profile", r)); }
      var d = r.data || {};
      if (r.status === 202) {              // waits for the emailed link: nothing changed, the fields go back to what the account has
        form.display_name.value = current.display_name; form.username.value = current.username;
        M.report(status, M.outcome("name", r), SG.flash);
        return;
      }
      current = { display_name: d.display_name || "", username: d.username };
      if (form.password) { form.password.value = ""; }
      if (form.code) { form.code.value = ""; }
      sync();
      var who = byId("account-open"), label = who && who.querySelector(".btn-text");
      if (label) { label.textContent = d.username; }
      // a name or username applies at once (no emailed link); the card says "Saved" next to itself and as a flash
      M.report(status, M.outcome((d.changed || []).indexOf("username") >= 0 ? "username" : "name", r), SG.flash);
    });
  });
})();
