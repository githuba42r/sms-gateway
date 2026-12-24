(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var token = byId("link-box").getAttribute("data-token");

  byId("verify-go").addEventListener("click", function (ev) {
    var btn = ev.currentTarget;
    SG.setBusy(btn, true, "Confirming your email address");
    SG.api("POST", "/api/v1/auth/verify-email", { token: token }).then(function (res) {
      SG.setBusy(btn, false);
      if (!res.ok) {
        return SG.flash("This link is invalid, was already used or has expired. Sign up again or ask an administrator.");
      }
      try { window.history.replaceState(null, "", "/login"); } catch (e) { /* ignore */ }
      var d = res.data || {}, msg;
      if (d.email) { msg = "Your email address was changed to " + d.email + "."; }
      else if (d.status === "pending") { msg = "Email confirmed. An administrator must now approve your account before you can sign in."; }
      else { msg = "Email confirmed. You can sign in now."; }
      byId("verify-msg").textContent = msg;
      byId("verify-box").hidden = true;
      byId("verify-done").hidden = false;
    });
  });
})();
