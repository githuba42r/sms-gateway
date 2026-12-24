// GET /pair (Task 48): shows the one-time code from the URL fragment (#code=...) next to the server address. The fragment
// never reaches the server. Only characters of the code alphabet are shown; anything else is ignored.
(function () {
  "use strict";
  var m = /(?:^#|&)code=([A-Za-z0-9 -]{4,20})(?:&|$)/.exec(window.location.hash || "");
  var el = document.getElementById("landing-code");
  if (!m || !el) { return; }
  var code = m[1].toUpperCase().replace(/[^ABCDEFGHJKMNPQRSTUVWXYZ23456789]/g, "");
  if (code.length >= 4) { el.textContent = code; }
})();
