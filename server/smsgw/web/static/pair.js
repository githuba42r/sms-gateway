(function () {
  "use strict";
  var SG = window.SG, qrBox = document.getElementById("qr"), expires = 0, timer = null;
  var NS = "http://www.w3.org/2000/svg";

  function drawQr(text) {
    var q = window.qrcode(0, "M");
    q.addData(text, "Byte");
    q.make();
    var n = q.getModuleCount(), m = 4, size = n + 2 * m, d = "";
    for (var r = 0; r < n; r++) {
      for (var c = 0; c < n; c++) {
        if (q.isDark(r, c)) { d += "M" + (c + m) + " " + (r + m) + "h1v1h-1z"; }
      }
    }
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 " + size + " " + size);
    svg.setAttribute("shape-rendering", "crispEdges");
    var bg = document.createElementNS(NS, "rect");
    bg.setAttribute("width", size); bg.setAttribute("height", size); bg.setAttribute("fill", "#fff");
    var path = document.createElementNS(NS, "path");
    path.setAttribute("d", d); path.setAttribute("fill", "#000");
    svg.appendChild(bg); svg.appendChild(path);
    SG.clear(qrBox).appendChild(svg);
  }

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
