// Contact names for phone numbers (display only). Same matching as the web app (convmodel.nameIndex): the digits of a synced
// contact's number against the digits of the conversation address; a free-form sender id (letters) never matches.
(function (root) {
  "use strict";
  function isPhone(address) { return /^\+?[0-9]{6,15}$/.test(String(address || "").replace(/[\s-]/g, "")); }
  function digits(s) { return String(s || "").replace(/\D/g, ""); }
  // index(contacts) -> lookup(address) -> contact name or "".
  function index(contacts) {
    var by = {};
    (contacts || []).forEach(function (c) {
      if (!c || !c.name) { return; }
      (c.numbers || []).forEach(function (n) { var d = digits(n && n.number); if (d && !by[d]) { by[d] = c.name; } });
    });
    return function (address) { return isPhone(address) ? (by[digits(address)] || "") : ""; };
  }
  // The two lines shown for a conversation or thread: the name (when known) first, the number second.
  function label(name, address) { return name ? { title: name, subtitle: address } : { title: address, subtitle: "" }; }
  var api = { index: index, label: label, isPhone: isPhone };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGNames = api; }
})(typeof self !== "undefined" ? self : this);
