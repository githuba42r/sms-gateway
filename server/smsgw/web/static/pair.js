// /devices/pair: the pairing panel, open from the start (Task 48: success arrives live; "Pair another device" issues a new code).
(function () {
  "use strict";
  var panel = window.SGPairPanel.mount("pair", {});
  if (panel) { panel.open(); }
})();
