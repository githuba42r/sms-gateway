(function () {
  "use strict";
  var SG = window.SG;
  SG.api("GET", "/api/v1/admin/overview").then(function (res) {
    if (!res.ok) { return; }
    var s = res.data.services;
    document.getElementById("s-fcm").textContent = s.fcm ? "configured" : "not configured";
    document.getElementById("s-auth").textContent = s.firebase_auth ? "on" : "off";
    document.getElementById("s-smtp").textContent = s.smtp ? "configured" : "not configured";
  });
})();
