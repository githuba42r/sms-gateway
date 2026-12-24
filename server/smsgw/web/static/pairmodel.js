// Pairing panel model (Task 48), DOM-free: runs under node (tests/web/js/pairmodel.test.js) and in the browser (window.SGPairModel).
(function (root) {
  "use strict";

  var QR_MAX_CHARS = 120;

  function countdown(expires, nowS) {
    var left = Math.floor(expires - nowS);
    if (left <= 0) { return { expired: true, text: "This code has expired." }; }
    return { expired: false, text: "Expires in " + Math.floor(left / 60) + ":" + ("0" + (left % 60)).slice(-2) };
  }

  // The QR the web shows: the short pair URL when the server sent one (Task 48), else the older JSON payload.
  function qrText(res) {
    if (res && typeof res.qr_text === "string" && res.qr_text && res.qr_text.length <= QR_MAX_CHARS) { return res.qr_text; }
    return res ? res.payload_json : "";
  }

  // Does a live event belong to the code this panel is showing?
  function isMine(data, pairingId) { return !!(data && pairingId && data.pairing_id === pairingId); }

  function successText(data, clean) {
    var name = (clean || String)(data && data.name ? data.name : "the phone");
    return (data && data.repaired ? "Paired again successfully: " : "Paired successfully: ") + name;
  }

  function hostOf(url) { var m = /^[a-z]+:\/\/([^/]+)/i.exec(url || ""); return m ? m[1] : (url || ""); }

  var api = { countdown: countdown, qrText: qrText, isMine: isMine, successText: successText, hostOf: hostOf, QR_MAX_CHARS: QR_MAX_CHARS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGPairModel = api; }
})(this);
