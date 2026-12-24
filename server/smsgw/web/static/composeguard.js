// Send guard model (Task 49), DOM-free so it runs under node (tests/web/js/composeguard.test.js) and in the browser
// (window.SGComposeGuard). A phone is "connected" when the server keeps it in the stored status `active`; the device
// list reports that as `online` or `stale` (heartbeat age), while unreachable / unregistered / blocked / revoked are
// reported as themselves. Sending is blocked unless the CHOSEN phone is connected (the server refuses it otherwise).
(function (root) {
  "use strict";

  var CONNECTED = { online: true, stale: true };
  var NONE_TEXT = "No phone is connected. Pair a phone on the Devices page to send messages.";
  var OFFLINE_TEXT = "No phone is connected. Wait for your phone to come online, or check it on the Devices page.";
  var SELECTED_TEXT = "The selected phone is not connected. Choose a connected phone, or wait for it to come online.";

  function isConnected(d) { return !!d && CONNECTED[d.status] === true; }

  // -> { state: ok | none | unconnected | selected_unconnected, canSend, text }
  function evaluate(devices, selectedId) {
    var list = devices || [];
    if (!list.length) { return { state: "none", canSend: false, text: NONE_TEXT }; }
    if (!list.some(isConnected)) { return { state: "unconnected", canSend: false, text: OFFLINE_TEXT }; }
    var sel = list.filter(function (d) { return d.id === selectedId; })[0];
    if (sel && !isConnected(sel)) { return { state: "selected_unconnected", canSend: false, text: SELECTED_TEXT }; }
    return { state: "ok", canSend: true, text: "" };
  }

  // Server refusals worth a specific sentence (the guard normally prevents them; a race can still produce one).
  function refusalText(code) {
    if (code === "no_connected_device") { return OFFLINE_TEXT; }
    if (code === "device_not_connected") { return SELECTED_TEXT; }
    return "";
  }

  var api = { isConnected: isConnected, evaluate: evaluate, refusalText: refusalText,
              NONE_TEXT: NONE_TEXT, OFFLINE_TEXT: OFFLINE_TEXT, SELECTED_TEXT: SELECTED_TEXT };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGComposeGuard = api; }
})(this);
