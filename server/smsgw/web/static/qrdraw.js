// Draws a QR code into a box as an SVG path (DOM APIs only, no inline style). Needs vendor/qrcode.js.
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  function draw(box, text) {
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
    while (box.firstChild) { box.removeChild(box.firstChild); }
    box.appendChild(svg);
  }
  window.SGQr = { draw: draw };
})();
