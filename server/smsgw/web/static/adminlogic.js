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

  // What each row action looks like and says (Task 35). Every name uses the label the row SHOWS (userLabel: the e-mail of a cloud
  // user), never the raw username (`firebase:...`), so a screen-reader user hears what a sighted user reads. `clean` is the
  // browser's sanitiser (identity under node).
  function actionSpecs(u, meId, clean) {
    var c = clean || function (s) { return s; }, name = c(userLabel(u)), base = "/api/v1/admin/users/" + u.id;
    var table = {
      "details": { icon: "eye", label: "View details of " + name, kind: "default", href: "/admin/users/" + u.id },
      "approve": { icon: "user-check", label: "Approve " + name, kind: "primary", verb: "POST", path: "/api/v1/admin/accounts/" + u.id + "/approve", msg: "Account approved." },
      "reject": { icon: "user-x", label: "Reject " + name, kind: "danger", verb: "POST", path: "/api/v1/admin/accounts/" + u.id + "/reject", msg: "Account rejected.", confirm: "Reject " + name + "?" },
      "resend": { icon: "mail", label: "Resend the invitation to " + name, kind: "default", verb: "POST", path: base + "/resend-invite", msg: "Invitation sent again; earlier links no longer work." },
      "revoke": { icon: "trash", label: "Revoke the invitation for " + name, kind: "danger", verb: "DELETE", path: base + "/invite", msg: "Invitation revoked.", confirm: "Revoke the invitation for " + name + "? The account is removed." },
      "block": { icon: "ban", label: "Block " + name, kind: "danger", verb: "POST", path: base + "/block", msg: "User blocked.", confirm: "Block " + name + "? Their sessions, API keys, devices and webhooks stop working immediately. Reversible." },
      "unblock": { icon: "unlock", label: "Unblock " + name, kind: "default", verb: "POST", path: base + "/unblock", msg: "User unblocked." },
      "disable-2fa": { icon: "shield-off", label: "Turn off two-factor authentication for " + name, kind: "danger", verb: "POST", path: base + "/disable-totp", msg: "Two-factor authentication disabled.", confirm: "Turn off two-factor authentication for " + name + "? This is logged." }
    };
    return userActions(u, meId).map(function (id) { var s = table[id]; s.id = id; return s; });
  }

  // Row actions of a device on the user-detail page; the name is the one shown in the row.
  function deviceActionSpecs(d, clean) {
    var c = clean || function (s) { return s; }, name = c(d.name), out = [];
    if (d.status === "blocked") {
      out.push({ id: "unblock", icon: "unlock", label: "Unblock device " + name, kind: "default", verb: "POST", path: "/api/v1/admin/devices/" + d.id + "/unblock", msg: "Device unblocked (failed jobs stay failed)." });
    } else if (d.status !== "revoked") {      // an `unregistered` device can reactivate itself, so it can be blocked too
      out.push({ id: "block", icon: "ban", label: "Block device " + name, kind: "danger", verb: "POST", path: "/api/v1/admin/devices/" + d.id + "/block", msg: "Device blocked.",
                 confirm: "Block " + name + "? It is rejected at once and its queued messages fail. Reversible." });
    }
    out.push({ id: "remove", icon: "trash", label: "Remove device " + name, kind: "danger", verb: "DELETE", path: "/api/v1/admin/devices/" + d.id, msg: "Device removed.",
               prompt: "Removing deletes the device and its messages and jobs. Type the device name (" + name + ") to confirm:" });
    return out;
  }

  var api = { userLabel: userLabel, statusLabel: statusLabel, userActions: userActions, actionSpecs: actionSpecs, deviceActionSpecs: deviceActionSpecs };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGAdminLogic = api; }
})(this);
