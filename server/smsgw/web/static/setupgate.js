// "Set up a new authenticator" gate shown after email recovery (/account/security?setup=1). DOM-free so it
// runs under node (tests/web/js/setupgate.test.js). Skipping needs a second, explicit confirmation.
(function (root) {
  "use strict";
  function wantsForcedSetup(search, status) {
    if (!status || status.totp_enabled) { return false; }
    return /(?:^|[?&])setup=1(?:&|$)/.test(String(search || ""));
  }
  function create() {
    var st = "forced";
    return {
      state: function () { return st; },
      skip: function () { if (st === "forced") { st = "confirm"; } return st; },
      back: function () { if (st === "confirm") { st = "forced"; } return st; },
      confirmSkip: function () { if (st === "confirm") { st = "skipped"; } return st; },
      enrolled: function () { st = "done"; return st; }
    };
  }
  var api = { create: create, wantsForcedSetup: wantsForcedSetup };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGSetupGate = api; }
})(this);
