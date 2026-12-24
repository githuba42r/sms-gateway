// Pure helper for the thread view (tests/web/js/threadmerge.test.js).
// The message API does not expose the originating job id, so a synced outgoing message is matched to a
// pending send by identical body, direction "out" and a time window around the send:
//   createdMs - SLACK_MS <= ts_ms <= createdMs + MAX_AGE_MS.
// Entries flagged `failed` (job failed/expired/unknown) are never matched: they stay as NOT SENT.
// Matching is one-to-one; among candidates the entry whose createdMs is closest to the message wins.
(function (root) {
  "use strict";
  var SLACK_MS = 120000, MAX_AGE_MS = 600000;
  // pending: [{text, createdMs, failed?}]; msgs: [{direction, body, ts_ms}] -> {pending: left, matched: removed}
  function reconcile(pending, msgs) {
    var left = pending.slice(), matched = [];
    msgs.forEach(function (m) {
      if (m.direction !== "out") { return; }
      var best = -1, bestDist = Infinity;
      left.forEach(function (p, i) {
        if (p.failed || p.text !== m.body) { return; }
        if (m.ts_ms < p.createdMs - SLACK_MS || m.ts_ms > p.createdMs + MAX_AGE_MS) { return; }
        var d = Math.abs(m.ts_ms - p.createdMs);
        if (d < bestDist) { best = i; bestDist = d; }
      });
      if (best >= 0) { matched.push(left[best]); left.splice(best, 1); }
    });
    return { pending: left, matched: matched };
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { reconcile: reconcile }; }
  else { root.SGThreadMerge = { reconcile: reconcile }; }
})(this);
