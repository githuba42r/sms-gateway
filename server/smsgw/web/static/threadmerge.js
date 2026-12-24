// Pure helper for the thread view (tests/web/js/threadmerge.test.js).
// The message API does not expose the originating job id, so a synced outgoing message is matched to a
// pending send by identical body, direction "out" and ts_ms not earlier than the send time minus slack.
// Each message consumes at most one pending send.
(function (root) {
  "use strict";
  var SLACK_MS = 120000;
  // pending: [{text, createdMs, ...}]; msgs: [{direction, body, ts_ms}] -> {pending: left, matched: removed}
  function reconcile(pending, msgs, slackMs) {
    var slack = slackMs === undefined ? SLACK_MS : slackMs;
    var left = pending.slice(), matched = [];
    msgs.forEach(function (m) {
      if (m.direction !== "out") { return; }
      for (var i = 0; i < left.length; i++) {
        if (left[i].text === m.body && m.ts_ms >= left[i].createdMs - slack) {
          matched.push(left[i]);
          left.splice(i, 1);
          return;
        }
      }
    });
    return { pending: left, matched: matched };
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { reconcile: reconcile }; }
  else { root.SGThreadMerge = { reconcile: reconcile }; }
})(this);
