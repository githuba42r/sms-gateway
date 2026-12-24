(function () {
  "use strict";
  var SG = window.SG;
  document.getElementById("setup-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, body = { username: f.username.value, password: f.password.value };
    SG.api("POST", "/setup", body).then(function (res) {
      if (!res.ok) { return SG.flash("Setup failed: " + SG.errorText(res)); }
      return SG.api("POST", "/api/v1/auth/login", body).then(function (r) {
        window.location.href = r.ok ? "/" : "/login";
      });
    });
  });
})();
