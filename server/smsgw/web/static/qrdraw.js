// Draws a QR code into a box as an SVG path (DOM APIs only, no inline style). Needs vendor/qrcode.js.
// Task 48: the smallest QR version that fits (type 0 = auto) at error correction M, a 4-module white quiet zone, and a whole number
// of pixels per module (at most MAX_PX wide) so the modules stay crisp; CSS may only shrink it (max-width: 100%).
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg", MAX_PX = 220;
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
    var px = size * Math.max(2, Math.floor(MAX_PX / size));
    svg.setAttribute("viewBox", "0 0 " + size + " " + size);
    svg.setAttribute("width", String(px));
    svg.setAttribute("height", String(px));
    svg.setAttribute("shape-rendering", "crispEdges");
    var bg = document.createElementNS(NS, "rect");
    bg.setAttribute("width", size); bg.setAttribute("height", size); bg.setAttribute("fill", "#fff");
    var path = document.createElementNS(NS, "path");
    path.setAttribute("d", d); path.setAttribute("fill", "#000");
    svg.appendChild(bg); svg.appendChild(path);
    while (box.firstChild) { box.removeChild(box.firstChild); }
    box.appendChild(svg);
  }
  window.SGQr = { draw: draw, MAX_PX: MAX_PX };
})();
