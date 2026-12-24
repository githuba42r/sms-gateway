// Pure helpers for the admin Users page (no DOM): which actions a row offers, and display labels.
// Runs under node (tests/web/js/adminlogic.test.js) and in the browser (window.SGAdminLogic).
(function (root) {
  "use strict";

  function userLabel(u) { return u.type === "cloud" && u.email ? u.email : u.username; }
  function statusLabel(u) { return u.status === "disabled" ? "blocked" : u.status; }

  // Action ids, in display order. Mirrors the server rules (the server enforces them; this only hides impossible buttons):
  // never block yourself; approve/reject only for accounts awaiting a decision; resend/revoke only for invitations.
  function userActions(u, meId) {
    var a = ["details"];
    if (u.status === "pending" || u.status === "unverified" || u.status === "rejected") { a.push("approve"); }
    if (u.status === "pending" || u.status === "unverified") { a.push("reject"); }
    if (u.status === "invited") { a.push("resend", "revoke"); }
    if (u.status === "active" && u.id !== meId) { a.push("block"); }
    if (u.status === "disabled") { a.push("unblock"); }
    if (u.totp_enabled) { a.push("disable-2fa"); }
    return a;
  }

  var api = { userLabel: userLabel, statusLabel: statusLabel, userActions: userActions };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGAdminLogic = api; }
})(this);
