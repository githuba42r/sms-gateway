(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var WEB = ["apiKey", "authDomain", "appId", "messagingSenderId"];

  function load() {
    SG.api("GET", "/api/v1/admin/auth").then(function (res) {
      if (!res.ok) { return; }
      var d = res.data, f = byId("fb-form"), wc = d.web_config || {};
      byId("fb-status").textContent = d.firebase_enabled && d.firebase_configured ? "on" : (d.firebase_enabled ? "enabled but incomplete" : "off");
      f.firebase_enabled.checked = d.firebase_enabled;
      f.project_id.value = d.project_id || "";
      WEB.forEach(function (k) { f[k].value = wc[k] || ""; });
      var s = byId("signup-form");
      s.signup_enabled.checked = d.signup_enabled; s.signup_requires_approval.checked = d.signup_requires_approval;
    });
  }
  function save(body) {
    SG.api("PUT", "/api/v1/admin/auth", body).then(function (r) {
      SG.flash(r.ok ? "Saved. Applies immediately." : SG.errorText(r), r.ok ? "ok" : "error");
      load();
    });
  }
  byId("fb-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, wc = { projectId: f.project_id.value.trim() };
    WEB.forEach(function (k) { if (f[k].value.trim()) { wc[k] = f[k].value.trim(); } });
    var body = { project_id: f.project_id.value.trim() || null, firebase_enabled: f.firebase_enabled.checked };
    body.web_config = f.project_id.value.trim() ? wc : null;
    if (!f.project_id.value.trim()) { body.firebase_enabled = false; }
    save(body);
  });
  byId("signup-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    save({ signup_enabled: f.signup_enabled.checked, signup_requires_approval: f.signup_requires_approval.checked });
  });
  load();
})();
