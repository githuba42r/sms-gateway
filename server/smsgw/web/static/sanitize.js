// JS twin of smsgw/web/sanitize.py; tested against docs/test-vectors-sanitize.json.
(function (root) {
  "use strict";
  function sanitize(text) {
    return String(text).replace(/[\p{Cf}\p{Cc}]/gu, function (ch) {
      if (ch === "\n" || ch === "\r" || ch === "\t") { return ch; }
      var hex = ch.codePointAt(0).toString(16).toUpperCase();
      while (hex.length < 4) { hex = "0" + hex; }
      return "⟦U+" + hex + "⟧";
    });
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = sanitize; }
  else { root.smsgwSanitize = sanitize; }
})(this);
