(function () {
  "use strict";
  var SG = window.SG, OPTS = ["projectId", "applicationId", "apiKey", "gcmSenderId"];

  function render(s) {
    document.getElementById("fcm-configured").textContent = s.configured ? "yes" : "no";
    document.getElementById("fcm-project").textContent = s.project_id || "-";
    document.getElementById("fcm-source").textContent = s.source ? "(from " + s.source + ")" : "";
    var f = document.getElementById("opts-form");
    OPTS.forEach(function (k) { if (s.client_options && s.client_options[k]) { f[k].value = s.client_options[k]; } });
  }

  function load() { return SG.api("GET", "/api/v1/admin/fcm").then(function (r) { if (r.ok) { render(r.data); } }); }

  function put(body, okMsg, done) {
    SG.api("PUT", "/api/v1/admin/fcm", body).then(function (res) {
      if (!res.ok) { return SG.flash(SG.errorText(res)); }
      SG.flash(okMsg, "ok");
      render(res.data);
      if (done) { done(); }
    });
  }

  document.getElementById("sa-file").addEventListener("change", function (e) {
    var file = e.target.files[0];
    if (!file) { return; }
    file.text().then(function (t) { document.querySelector("#sa-form textarea").value = t; });
  });

  document.getElementById("sa-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var ta = ev.target.sa;
    put({ service_account: ta.value }, "Service account validated and stored (encrypted).", function () {
      ta.value = "";    // never keep the secret in the page
      document.getElementById("sa-file").value = "";
    });
  });

  document.getElementById("opts-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var o = {};
    OPTS.forEach(function (k) { o[k] = ev.target[k].value.trim(); });
    put({ client_options: o }, "Client options saved. New pairing QR codes include them.");
  });
  document.getElementById("fcm-remove").addEventListener("click", function () {
    if (!window.confirm("Remove the stored Firebase service account and client options? Sending will stop working until you configure Firebase again.")) { return; }
    SG.api("DELETE", "/api/v1/admin/fcm").then(function (res) {
      if (!res.ok) { return SG.flash(SG.errorText(res)); }
      render(res.data);
      var f = document.getElementById("opts-form");
      OPTS.forEach(function (k) { f[k].value = ""; });
      SG.flash(res.data.configured
        ? "Stored configuration removed. Push is still configured from the FCM_SERVICE_ACCOUNT file; unset it and restart to disable push."
        : "Firebase configuration removed. Sending now returns 503 push_unavailable.", "ok");
    });
  });
  load();
})();
