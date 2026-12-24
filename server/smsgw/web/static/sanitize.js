// JS twin of smsgw/web/sanitize.py; tested against docs/test-vectors-sanitize.json.
// Pinned Cf ranges (same list as Python) + Cc controls; \n \r \t are kept.
(function (root) {
  "use strict";
  var BAD = /[\u{ad}\u{600}-\u{605}\u{61c}\u{6dd}\u{70f}\u{890}-\u{891}\u{8e2}\u{180e}\u{200b}-\u{200f}\u{202a}-\u{202e}\u{2060}-\u{2064}\u{2066}-\u{206f}\u{feff}\u{fff9}-\u{fffb}\u{110bd}\u{110cd}\u{13430}-\u{1343f}\u{1bca0}-\u{1bca3}\u{1d173}-\u{1d17a}\u{e0001}\u{e0020}-\u{e007f}\u{0}-\u{1f}\u{7f}-\u{9f}]/gu;
  function sanitize(text) {
    return String(text).replace(BAD, function (ch) {
      if (ch === "\n" || ch === "\r" || ch === "\t") { return ch; }
      var hex = ch.codePointAt(0).toString(16).toUpperCase();
      while (hex.length < 4) { hex = "0" + hex; }
      return "\u27e6U+" + hex + "\u27e7";
    });
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = sanitize; }
  else { root.smsgwSanitize = sanitize; }
})(this);
