(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }

  function render(s) {
    byId("mail-configured").textContent = s.configured ? "yes" : "no";
    byId("mail-source").textContent = s.source && s.source !== "none" ? "(from " + (s.source === "env" ? "environment" : "saved settings") + ")" : "";
    var f = byId("mail-form");
    f.host.value = s.host || "";
    f.port.value = s.port || "";
    f.security.value = s.security || "starttls";
    f.user.value = s.user || "";
    f.from.value = s.from || "";
    f.password.value = "";
    byId("pw-clear").checked = false;
    byId("pw-state").textContent = s.password_set
      ? "A password is stored. Leave the field empty to keep it; type a new one to replace it."
      : "No password is stored.";
  }
  function load() { return SG.api("GET", "/api/v1/admin/email").then(function (r) { if (r.ok) { render(r.data); } }); }

  byId("mail-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    var body = { host: f.host.value.trim(), security: f.security.value, user: f.user.value.trim(), from: f.from.value.trim() };
    if (f.port.value.trim()) { body.port = parseInt(f.port.value, 10); }
    if (f.password.value) { body.password = f.password.value; }
    else if (byId("pw-clear").checked) { body.password = ""; }      // explicit: remove the stored password
    SG.api("PUT", "/api/v1/admin/email", body).then(function (res) {
      if (!res.ok) { return SG.flash("Not saved: " + SG.errorText(res)); }
      SG.flash("Saved. The password is stored encrypted.", "ok");
      render(res.data);
    });
  });
  byId("mail-reset").addEventListener("click", function () {
    if (!window.confirm("Remove the saved SMTP settings and fall back to the environment?")) { return; }
    SG.api("DELETE", "/api/v1/admin/email").then(function (res) {
      if (!res.ok) { return SG.flash(SG.errorText(res)); }
      SG.flash("Saved settings removed.", "ok");
      render(res.data);
    });
  });
  byId("test-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    SG.api("POST", "/api/v1/admin/email/test", { to: ev.target.to.value.trim() }).then(function (res) {
      if (res.ok) { return SG.flash("Test email sent. Check the inbox.", "ok"); }
      SG.flash("Test failed: " + SG.errorText(res));
    });
  });
  load();
})();
