(function () {
  "use strict";
  var SG = window.SG, qrBox = document.getElementById("qr"), expires = 0, timer = null;

  function drawQr(text) { window.SGQr.draw(qrBox, text); }

  function tick() {
    var left = expires - Math.floor(Date.now() / 1000), cd = document.getElementById("countdown");
    if (left <= 0) {
      cd.textContent = "This code has expired.";
      document.getElementById("code").textContent = "expired";
      document.getElementById("renew").hidden = false;
      SG.clear(qrBox);
      clearInterval(timer);
      return;
    }
    cd.textContent = "Expires in " + Math.floor(left / 60) + ":" + ("0" + (left % 60)).slice(-2);
  }

  function issue() {
    document.getElementById("renew").hidden = true;
    SG.api("POST", "/api/v1/devices/pair", {}).then(function (res) {
      if (!res.ok) { return SG.flash("Could not create a pairing code: " + SG.errorText(res)); }
      document.getElementById("code").textContent = res.data.code;
      expires = res.data.expires;
      try { drawQr(res.data.payload_json); } catch (e) { SG.flash("QR rendering failed; use the one-time code."); }
      clearInterval(timer);
      timer = setInterval(tick, 1000);
      tick();
    });
  }
  document.getElementById("renew").addEventListener("click", issue);
  issue();
})();
