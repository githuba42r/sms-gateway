// Pairing panel model (Task 48), DOM-free: runs under node (tests/web/js/pairmodel.test.js) and in the browser (window.SGPairModel).
(function (root) {
  "use strict";

  var QR_MAX_CHARS = 120;

  function countdown(expires, nowS) {
    var left = Math.floor(expires - nowS);
    if (left <= 0) { return { expired: true, text: "This code has expired." }; }
    return { expired: false, text: "Expires in " + Math.floor(left / 60) + ":" + ("0" + (left % 60)).slice(-2) };
  }

  // The QR the web shows: the short pair URL when the server sent one (Task 48), else the older JSON payload.
  function qrText(res) {
    if (res && typeof res.qr_text === "string" && res.qr_text && res.qr_text.length <= QR_MAX_CHARS) { return res.qr_text; }
    return res ? res.payload_json : "";
  }

  // Does a live event belong to the code this panel is showing?
  function isMine(data, pairingId) { return !!(data && pairingId && data.pairing_id === pairingId); }

  function successText(data, clean) {
    var name = (clean || String)(data && data.name ? data.name : "the phone");
    return (data && data.repaired ? "Paired again successfully: " : "Paired successfully: ") + name;
  }

  // Task 50: the panel polls GET /api/v1/pairing/<id> while its code is pending (the live event may never get through a proxy).
  var POLL_MS = 3000;

  // What a status-poll answer means: "paired" | "expired" | "stop" (404: not ours / gone; the countdown takes over) | "wait".
  function statusAction(res) {
    if (!res) { return "wait"; }
    if (res.status === 404) { return "stop"; }
    var d = res.ok && res.data;
    if (!d) { return "wait"; }
    if (d.status === "used") { return "paired"; }
    if (d.status === "expired") { return "expired"; }
    return "wait";
  }

  // Watches one pending code through BOTH signals: the live events (call paired(data) / expired(data)) and a status poll every
  // POLL_MS (never two requests in flight). The first conclusive signal wins: onPaired(data) or onExpired() is called once,
  // then everything stops. o: {pairingId, fetch(id) -> Promise<{status, ok, data}>, timers, intervalMs, onPaired, onExpired}
  function watch(o) {
    var timers = o.timers || { setTimeout: function (f, d) { return setTimeout(f, d); }, clearTimeout: function (h) { clearTimeout(h); } };
    var ms = o.intervalMs || POLL_MS, done = false, handle = null;
    function halt() { done = true; if (handle !== null) { timers.clearTimeout(handle); handle = null; } }
    function finish(kind, data) {
      if (done) { return false; }
      halt();
      if (kind === "paired") { if (o.onPaired) { o.onPaired(data); } } else if (o.onExpired) { o.onExpired(); }
      return true;
    }
    function schedule() { if (!done) { handle = timers.setTimeout(tick, ms); } }
    function tick() {
      handle = null;
      if (done) { return; }
      var p;
      try { p = Promise.resolve(o.fetch(o.pairingId)); } catch (e) { p = Promise.reject(e); }
      p.then(function (res) {
        if (done) { return; }
        var a = statusAction(res), d = res && res.data;
        if (a === "paired") {
          finish("paired", { pairing_id: o.pairingId, device_id: d.device_id, name: d.name, repaired: !!d.repaired });
        } else if (a === "expired") { finish("expired"); } else if (a === "stop") { halt(); } else { schedule(); }
      }, function () { schedule(); });
    }
    schedule();
    return {
      paired: function (data) { return isMine(data, o.pairingId) ? finish("paired", data) : false; },
      expired: function (data) { return isMine(data, o.pairingId) ? finish("expired") : false; },
      stop: halt,
      done: function () { return done; }
    };
  }

  // host[:port] of a URL: no scheme, no path, query, fragment or trailing slash (Task 50: what the app's "Server host" field takes).
  function hostOf(url) {
    var s = String(url || "").trim().replace(/^[a-z][a-z0-9+.-]*:\/\//i, "");
    return s.split(/[/?#]/)[0].replace(/^[^@]*@/, "").toLowerCase();
  }

  var SUCCESS_LINGER_MS = 30000, SUCCESS_FADE_MS = 400;
  var api = { SUCCESS_LINGER_MS: SUCCESS_LINGER_MS, SUCCESS_FADE_MS: SUCCESS_FADE_MS, countdown: countdown, qrText: qrText, isMine: isMine, successText: successText, hostOf: hostOf, QR_MAX_CHARS: QR_MAX_CHARS,
              statusAction: statusAction, watch: watch, POLL_MS: POLL_MS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGPairModel = api; }
})(this);
