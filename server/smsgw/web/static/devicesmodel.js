// Devices page model (Task 43), DOM-free so it runs under node (tests/web/js/devicesmodel.test.js) and in the browser
// (window.SGDevices): the removal request, the confirmation copy and the "was the phone notified" messages.
(function (root) {
  "use strict";

  var NOT_NOTIFIED = "Device removed, but the phone could not be notified (it will reset itself the next time it connects).";

  function removeRequest(id) {
    return { method: "DELETE", path: "/api/v1/devices/" + encodeURIComponent(id), body: { confirm: "remove" } };
  }
  function removeDoneText(data) {
    return data && data.phone_notified === true ? "Device removed. The phone was notified." : NOT_NOTIFIED;
  }
  function reasonHint(reason) {
    switch (reason) {
      case "fcm_unconfigured": return "Push notifications are not set up on this server.";
      case "push_failed": return "The push message could not be delivered.";
      case "not_pushable": return "The phone has no usable push address.";
      default: return "";
    }
  }
  function removeCopy(name) {
    return { title: "Remove " + name + "?",
             consequence: "The device is deleted from this server together with its messages, queued sends and synced contacts. " +
                          "The phone is told to reset itself first; if it is offline it resets the next time it connects. This cannot be undone." };
  }

  // Contacts sync on the device card (Task 45). `line` is SGContacts.syncedLine(entry) ("" when never synced).
  function syncLabel(name) { return "Sync contacts from " + name; }
  function forgetLabel(name) { return "Forget synced contacts from " + name; }
  function contactsLine(line) { return line || "No contacts synced yet"; }
  function noteClass(kind) { return "small " + (kind === "ok" ? "ok" : kind === "error" ? "danger" : "muted"); }

  // Task 74b: device alerts from GET /api/v1/devices (`alerts`). Only known kinds are shown; the text names nobody.
  var ALERT_TEXT = {
    number_conflict: "Someone tried to register this phone's number on another account on this server. " +
                     "If this was you, remove this device from your account first."
  };
  function alertsOf(d) {
    return ((d && Array.isArray(d.alerts)) ? d.alerts : []).filter(function (a) { return a && alertText(a.kind) !== ""; });
  }
  function alertText(kind) { return Object.prototype.hasOwnProperty.call(ALERT_TEXT, kind) ? ALERT_TEXT[kind] : ""; }
  function dismissRequest(id, kind) {
    return { method: "DELETE", path: "/api/v1/devices/" + encodeURIComponent(id) + "/alerts/" + encodeURIComponent(kind) };
  }

  var api = { alertsOf: alertsOf, alertText: alertText, dismissRequest: dismissRequest, syncLabel: syncLabel, forgetLabel: forgetLabel, contactsLine: contactsLine, noteClass: noteClass, removeRequest: removeRequest, removeDoneText: removeDoneText, reasonHint: reasonHint, removeCopy: removeCopy,
              NOT_NOTIFIED: NOT_NOTIFIED };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGDevices = api; }
})(this);
