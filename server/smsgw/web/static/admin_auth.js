(function () {
  "use strict";
  var SG = window.SG, AS = window.SGAuthSteps;
  function byId(id) { return document.getElementById(id); }
  var WEB = ["apiKey", "authDomain", "appId", "messagingSenderId"];
  var sdkVendored = !byId("sdk-missing");       // the template emits #sdk-missing only when the bundle is really missing (never guess from the push banner)
  var WHEN = {};      // the static "You're done when ..." sentences, shown until a step is done
  ["done-gconfig", "done-genabled", "done-glogin"].forEach(function (id) { WHEN[id] = byId(id).textContent; });

  function setDone(id, v, whenText) {
    var el = byId(id);
    el.textContent = v.done ? v.text : (whenText || v.text);
    el.className = "done-when" + (v.done ? " ok" : "");
  }

  function render(d, smtp, publicEnabled) {
    var f = byId("fb-form"), wc = d.web_config || {};
    byId("fb-status").textContent = d.firebase_enabled && d.firebase_configured ? "on" : (d.firebase_enabled ? "enabled but incomplete" : "off");
    f.firebase_enabled.checked = d.firebase_enabled;
    f.project_id.value = d.project_id || "";
    WEB.forEach(function (k) { f[k].value = wc[k] || ""; });
    var s = byId("signup-form");
    s.signup_enabled.checked = d.signup_enabled; s.signup_requires_approval.checked = d.signup_requires_approval;

    var v = AS.view(d, { sdkVendored: sdkVendored, smtp: smtp, publicEnabled: publicEnabled });
    setDone("done-signup", v.signup);
    setDone("done-gconfig", v.gConfig, WHEN["done-gconfig"]);
    setDone("done-genabled", v.gEnabled, WHEN["done-genabled"]);
    setDone("done-glogin", v.gLogin, WHEN["done-glogin"]);
    byId("fb-status-local").textContent = "on";
    byId("lnk-providers").href = v.links.providers;
    byId("lnk-general").href = v.links.general;
    byId("lnk-domains").href = v.links.domains;
    byId("step4-links-note").hidden = v.links.specific;
    var pf = byId("phone-signin-form");
    if (pf) {
      var ready = d.phone_signin_ready !== false;
      pf.phone_signin_enabled.checked = !!d.phone_signin_enabled;
      pf.phone_signin_enabled.disabled = !ready && !d.phone_signin_enabled;
      byId("phone-push-missing").hidden = ready;
      byId("phone-status").textContent = d.phone_signin_enabled ? (ready ? "on" : "on, but push messaging is not ready") : "off";
      var c = d.phone_signin_counts || {};
      [["pc-email", "users_with_email"], ["pc-mobile", "users_with_mobile_field"], ["pc-sim", "users_with_sim_number"],
       ["pc-approving", "users_with_approving_phone"]].forEach(function (x) {
        byId(x[0]).textContent = typeof c[x[1]] === "number" ? String(c[x[1]]) : "-";
      });
      var dp = byId("done-phone");
      if (d.phone_signin_enabled && ready) { dp.textContent = "Phone sign-in is on: the login page opens on the Phone tab."; dp.className = "done-when ok"; }
    }
    var gr = byId("google-required-form");
    if (gr && window.SGGoogleLinksModel) {           // step 3: "Require Google sign-in" (googlelinksmodel.js decides)
      var rv = window.SGGoogleLinksModel.requiredView(d, { sdkVendored: sdkVendored });
      gr.google_required.checked = rv.checked;
      gr.google_required.disabled = rv.disabled;
      setDone("done-google-required", rv);
    }
    var all = byId("auth-overall");
    all.textContent = "Current state: " + v.local.text + " " + v.signup.text + " Google sign-in: " + (v.allDone ? "ready" : (d.firebase_enabled ? "not ready yet" : "off (optional)")) + ".";
    all.className = "status-line ok";
  }

  function load() {
    Promise.all([SG.api("GET", "/api/v1/admin/auth"), SG.api("GET", "/api/v1/admin/overview"),
                 SG.api("GET", "/api/v1/auth/firebase-config")]).then(function (r) {
      if (!r[0].ok) { return; }
      var smtp = r[1].ok && r[1].data && r[1].data.services ? !!r[1].data.services.smtp : null;
      var pub = r[2].ok && r[2].data ? !!r[2].data.enabled : null;
      render(r[0].data, smtp, pub);
    });
  }
  function save(body) {
    SG.api("PUT", "/api/v1/admin/auth", body).then(function (r) {
      SG.flash(r.ok ? "Saved. Applies immediately." : SG.errorText(r), r.ok ? "ok" : "error");
      load();
    });
  }
  var host = document.body.dataset.serverHost;
  if (host) { byId("server-host").textContent = host; }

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
  var grf = byId("google-required-form");
  if (grf) {
    grf.addEventListener("submit", function (ev) {
      ev.preventDefault();
      save({ google_required: grf.google_required.checked });
    });
  }
  var psf = byId("phone-signin-form");
  if (psf) {
    psf.addEventListener("submit", function (ev) {
      ev.preventDefault();
      save({ phone_signin_enabled: psf.phone_signin_enabled.checked });
    });
  }
  load();
})();
