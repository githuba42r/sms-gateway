(function () {
  "use strict";
  var SG = window.SG;
  SG.api("GET", "/api/v1/admin/fcm").then(function (r) {
    document.getElementById("guide-state").textContent = r.ok ? (r.data.configured ? "configured" : "not configured") : "unknown";
  });
})();
