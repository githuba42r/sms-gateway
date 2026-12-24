(function () {
  "use strict";
  var SG = window.SG;
  document.getElementById("signup-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    SG.api("POST", "/api/v1/auth/signup", { username: f.username.value, password: f.password.value })
      .then(function (res) {
        if (!res.ok) { return SG.flash("Sign up failed: " + SG.errorText(res)); }
        var pending = res.data && res.data.status !== "active";
        SG.flash(pending ? "Account created. An administrator must approve it before you can sign in."
                         : "Account created. You can sign in now.", "ok");
        f.reset();
      });
  });
})();
