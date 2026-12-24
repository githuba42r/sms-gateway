(function () {
  "use strict";
  var SG = window.SG;
  document.getElementById("signup-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    SG.api("POST", "/api/v1/auth/signup", { username: f.username.value, email: f.email.value.trim(), password: f.password.value })
      .then(function (res) {
        if (!res.ok) { return SG.flash("Sign up failed: " + SG.errorText(res)); }
        var st = res.data && res.data.status;
        SG.flash(st === "unverified" ? "Check your email: open the verification link we sent to finish creating the account."
               : st === "pending" ? "Account created. An administrator must approve it before you can sign in."
               : "Account created. You can sign in now.", "ok");
        f.reset();
      });
  });
})();
