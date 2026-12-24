// Live updates glue (Task 48): SG.live.on(type, fn) subscribes a page to GET /api/v1/events. ONE stream per page, opened on the
// first subscription (pages that never subscribe never connect). Without EventSource the calls are no-ops and the pages' slow
// safety polls keep them current. Same-origin, so the strict CSP (connect-src falls back to default-src 'self') allows it.
(function () {
  "use strict";
  var SG = window.SG, E = window.SGEvents, stream = null;
  var SAFETY_POLL_MS = 60000;

  function ensure() {
    if (stream || typeof window.EventSource !== "function") { return stream; }
    stream = E.createStream({ url: "/api/v1/events", factory: function (u) { return new window.EventSource(u); } });
    stream.start();
    return stream;
  }

  SG.live = {
    on: function (type, fn) { var s = ensure(); return s ? s.on(type, fn) : function () {}; },
    onState: function (fn) { var s = ensure(); return s ? s.onState(fn) : function () {}; },
    state: function () { return stream ? stream.state() : "unavailable"; },
    debounce: E.debounce,
    SAFETY_POLL_MS: SAFETY_POLL_MS
  };
})();
