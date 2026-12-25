// DOM-free model of a conversation thread (Task 53; tests/web/js/threadmodel.test.js).
// The thread is one stream from GET /api/v1/messages: the phone's messages plus the account's send jobs as direction "out" entries
// that carry job_id, state, segments_* and failure_reason. This file decides what a job entry says (a visible label plus an icon
// name from the sprite), how entries are ordered ((ts_ms, id), as on the server) and whether a thread still has jobs in flight.
(function (root) {
  "use strict";

  var WORDS = { queued: "Queued", leased: "Sending", sent: "Sent", delivered: "Delivered", failed: "Failed", expired: "Expired", unknown: "Unknown" };
  var ICONS = { queued: "circle-dashed", leased: "spinner", sent: "check", delivered: "circle-check", failed: "circle-x", expired: "ban", unknown: "help" };
  var REASONS = { ttl: "not sent in time", owner_disabled: "the account is disabled", fcm_not_configured: "push is not configured",
    device_repaired: "the phone was re-paired", lease_expired: "the phone did not report back", device_reported_failure: "the phone reported a failure",
    late_report_after_unknown: "late report", late_report_after_expired: "late report" };
  var ACTIVE = { queued: true, leased: true, sent: true };

  function isJob(e) { return !!e && typeof e.job_id === "string" && e.job_id !== ""; }

  // "no_service" -> "no service"; known codes get a sentence; free text from the phone is kept as it is (the page cleans it).
  function reasonText(r) {
    if (typeof r !== "string" || r === "") { return ""; }
    if (REASONS[r]) { return REASONS[r]; }
    var mms = (typeof module !== "undefined" && module.exports) ? require("./attachmodel.js") : root.SGAttach;
    if (mms && mms.reasonText(r)) { return mms.reasonText(r); }        // MMS failure codes in plain language
    return /^[a-z0-9_]+$/.test(r) ? r.replace(/_/g, " ") : r;
  }

  function parts(e) {
    var total = e.segments_total || 0;
    if (total <= 1) { return ""; }
    var sent = (e.segments_sent || 0) + (e.segments_delivered || 0);
    if (e.state === "delivered") { return " " + (e.segments_delivered || 0) + "/" + total; }
    if (e.state === "sent") { return " " + Math.max(sent, 0) + "/" + total; }
    if (e.state === "leased" && sent > 0) { return " " + sent + "/" + total; }
    return "";
  }

  // {state, icon, label}: the label is what the user (and a screen reader) reads; the icon only decorates it.
  function statusInfo(e) {
    var st = WORDS[e.state] ? e.state : "unknown";
    var label = WORDS[st] + parts(e);
    var why = reasonText(e.failure_reason);
    if ((st === "failed" || st === "expired") && why) { label += ": " + why; }
    return { state: st, icon: ICONS[st], label: label };
  }

  function cssClass(e) {
    if (e.direction !== "out") { return "msg in"; }
    return isJob(e) ? "msg out job " + statusInfo(e).state : "msg out";
  }

  function sorted(list) {
    return list.slice().sort(function (a, b) {
      if (a.ts_ms !== b.ts_ms) { return a.ts_ms < b.ts_ms ? -1 : 1; }
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
  }

  // Changes whenever what is drawn for an entry changes (messages from the phone never change).
  function signature(e) {
    return [e.state, e.segments_total, e.segments_sent, e.segments_delivered, e.segments_failed, e.failure_reason,
            (e.attachments || []).map(function (a) { return a.id + ":" + a.state; }).join(";")].join("|");   // MMS parts arriving
  }

  function isActive(e) { return isJob(e) && !!ACTIVE[e.state]; }
  function hasActive(list) { return list.some(isActive); }

  var api = { statusInfo: statusInfo, cssClass: cssClass, sorted: sorted, signature: signature, isActive: isActive,
              hasActive: hasActive, isJob: isJob, reasonText: reasonText };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGThread = api; }
})(this);
