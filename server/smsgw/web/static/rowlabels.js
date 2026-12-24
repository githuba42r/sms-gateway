// Names for the per-row icon buttons on the data pages (tokens, webhooks), DOM-free so node tests them (Task 35). A button's
// accessible name must be unique within its page and use the words the row shows.
(function (root) {
  "use strict";
  // An unlabelled token is shown (and named) with the last four characters of its id, so two of them are never identical.
  function ref(t) { return "ref " + String(t.id || "").slice(-4); }
  function tokenShownLabel(t) { return t.label || "(no label, " + ref(t) + ")"; }
  // "Revoke token CI, created <date>, scopes send, device Pixel": the created date tells unlabelled tokens apart.
  function tokenRevokeLabel(t, fmt, devNames, clean) {
    var c = clean || function (s) { return s; };
    var what = t.label ? "token " + c(t.label) : "unlabelled token (" + ref(t) + ")";
    var parts = ["created " + fmt(t.created_ts, false)];
    if (t.scopes && t.scopes.length) { parts.push("scopes " + t.scopes.join(", ")); }
    if (t.device_id) { parts.push("device " + c((devNames && devNames[t.device_id]) || t.device_id)); }
    return "Revoke " + what + ", " + parts.join(", ");
  }
  var api = { tokenShownLabel: tokenShownLabel, tokenRevokeLabel: tokenRevokeLabel };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGRowLabels = api; }
})(this);
