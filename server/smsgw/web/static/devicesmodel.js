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

  var api = { removeRequest: removeRequest, removeDoneText: removeDoneText, reasonHint: reasonHint, removeCopy: removeCopy,
              NOT_NOTIFIED: NOT_NOTIFIED };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGDevices = api; }
})(this);
