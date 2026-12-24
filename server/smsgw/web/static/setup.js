(function () {
  "use strict";
  var SG = window.SG;
  document.getElementById("setup-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, body = { username: f.username.value, password: f.password.value };
    SG.api("POST", "/setup", body).then(function (res) {
      if (!res.ok) { return SG.flash("Setup failed: " + SG.errorText(res)); }
      return SG.api("POST", "/api/v1/auth/login", body).then(function (r) {
        if (!r.ok) { window.location.href = "/login"; return; }
        // offer (not force) two-factor enrolment and mention the CLI reset
        ev.target.hidden = true;
        document.querySelector("#setup-next").hidden = false;
        document.querySelector("h1").hidden = true;
      });
    });
  });
})();
