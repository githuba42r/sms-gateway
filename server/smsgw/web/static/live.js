// Live updates glue (Task 48): SG.live.on(type, fn) subscribes a page to GET /api/v1/events. ONE stream per page, opened on the
// first subscription (pages that never subscribe never connect). Without EventSource the calls are no-ops and the pages' slow
// safety polls keep them current. Same-origin, so the strict CSP (connect-src falls back to default-src 'self') allows it.
(function () {
  "use strict";
  var SG = window.SG, E = window.SGEvents, stream = null;
  var HIDDEN_CLOSE_MS = 60000;
  var SAFETY_POLL_MS = 60000, DOWN_POLL_MS = 15000;   // Task 50: pages poll faster while the stream is not healthy

  function ensure() {
    if (stream || typeof window.EventSource !== "function") { return stream; }
    stream = E.createStream({ url: "/api/v1/events", factory: function (u) { return new window.EventSource(u); } });
    stream.start();
    E.watchVisibility(stream, document, HIDDEN_CLOSE_MS);     // L1: a background tab does not hold one of the account's few streams
    return stream;
  }

  SG.live = {
    on: function (type, fn) { var s = ensure(); return s ? s.on(type, fn) : function () {}; },
    onState: function (fn) { var s = ensure(); return s ? s.onState(fn) : function () {}; },
    state: function () { return stream ? stream.state() : "unavailable"; },
    // healthy = open and a message (the server pings every 10 s) within 30 s; lastEventTs = ms of the last message, or null
    healthy: function () { return !!(stream && stream.healthy()); },
    lastEventTs: function () { return stream ? stream.lastEventTs() : null; },
    // is a page's safety poll due? every 15 s while the stream is down (or unavailable), every 60 s while it is healthy
    pollDue: function (lastLoadMs) { return E.pollDue(Date.now(), lastLoadMs, !!(stream && stream.healthy())); },
    debounce: E.debounce,
    SAFETY_POLL_MS: SAFETY_POLL_MS,
    DOWN_POLL_MS: DOWN_POLL_MS
  };
})();
