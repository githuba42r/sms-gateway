// Live updates (Task 48): a DOM-free model of the GET /api/v1/events (Server-Sent Events) client. Runs under node
// (tests/web/js/events.test.js) and in the browser (window.SGEvents; static/live.js gives pages SG.live.on(...)).
//
// createStream(o) wraps EventSource-like sources made by o.factory(url):
//  * typed events are dispatched to on(type, fn) handlers as fn(data, id); data is the parsed JSON object (frames whose data is
//    not a JSON object are ignored);
//  * on ANY error the source is closed and a new one is opened after a backoff (1 s, 2 s, 4 s ... 30 s, with jitter), carrying the
//    last seen id as ?last_event_id= (a fresh EventSource cannot set the Last-Event-ID header). The server replays what was missed
//    or sends `resync`; if no id was seen yet, a reconnect is dispatched as `resync` (the page reloads what it shows);
//  * health (Task 50): the server sends `event: ping` at the start and every 10 s while idle (EventSource cannot see comments).
//    healthy() = open and a message (ping or event) within the last 30 s; lastEventTs() exposes the time. A stream silent for
//    35 s (a proxy that buffers it or dropped it without telling) is closed and reopened. The backoff is reset only when a
//    message really arrived, not on open, so a proxy that accepts connections but delivers nothing cannot cause a storm.
//    ping is never dispatched to page handlers;
//  * pollInterval/pollDue: pages' safety polls run every 15 s while the stream is not healthy, every 60 s while it is;
//  * nothing is logged: a flaky connection must not fill the console.
(function (root) {
  "use strict";

  var MIN_MS = 1000, MAX_MS = 30000, CLOSED = 2;
  var HEALTHY_MS = 30000, SILENT_MS = 35000, CHECK_MS = 5000, POLL_HEALTHY_MS = 60000, POLL_DOWN_MS = 15000;

  function pollInterval(healthy) { return healthy ? POLL_HEALTHY_MS : POLL_DOWN_MS; }
  function pollDue(nowMs, lastLoadMs, healthy) {
    return lastLoadMs === null || lastLoadMs === undefined || nowMs - lastLoadMs >= pollInterval(healthy);
  }

  function backoff(attempt, rand, min, max) {
    min = min || MIN_MS; max = max || MAX_MS;
    var base = Math.min(max, min * Math.pow(2, Math.max(0, attempt)));
    return Math.round(base / 2 + (rand ? rand() : Math.random()) * base / 2);
  }

  function parseData(text) {
    try {
      var v = JSON.parse(text);
      return v !== null && typeof v === "object" && !Array.isArray(v) ? v : null;
    } catch (e) { return null; }
  }

  function withLastId(url, id) {
    if (!id) { return url; }
    return url + (url.indexOf("?") >= 0 ? "&" : "?") + "last_event_id=" + encodeURIComponent(id);
  }

  // SSE wire-format parser (for non-EventSource transports and tests). Returns {frames:[{event,data,id,retry}], rest}.
  function parse(text) {
    var frames = [], norm = String(text).replace(/\r\n?/g, "\n"), blocks = norm.split("\n\n"), rest = blocks.pop();
    blocks.forEach(function (block) {
      var f = { event: "message", data: null, id: null, retry: null }, data = [], any = false;
      block.split("\n").forEach(function (line) {
        if (line === "" || line.charAt(0) === ":") { return; }
        var i = line.indexOf(":"), field = i < 0 ? line : line.slice(0, i), value = i < 0 ? "" : line.slice(i + 1);
        if (value.charAt(0) === " ") { value = value.slice(1); }
        if (field === "event") { f.event = value; any = true; }
        else if (field === "data") { data.push(value); any = true; }
        else if (field === "id") { f.id = value; any = true; }
        else if (field === "retry" && /^\d+$/.test(value)) { f.retry = parseInt(value, 10); any = true; }
      });
      if (any) { f.data = data.length ? data.join("\n") : null; frames.push(f); }
    });
    return { frames: frames, rest: rest };
  }

  // Trailing debounce. maxMs (optional): a steady stream of calls still runs fn at least every maxMs (a burst of events must converge).
  function debounce(fn, ms, timers, maxMs) {
    var t = timers || { setTimeout: function (f, d) { return setTimeout(f, d); }, clearTimeout: function (h) { clearTimeout(h); } };
    var handle = null, cap = null;
    function run() {
      if (handle !== null) { t.clearTimeout(handle); handle = null; }
      if (cap !== null) { t.clearTimeout(cap); cap = null; }
      fn();
    }
    return function () {
      if (handle !== null) { t.clearTimeout(handle); }
      handle = t.setTimeout(run, ms);
      if (maxMs && cap === null) { cap = t.setTimeout(run, maxMs); }
    };
  }

  // o: {url, factory(url) -> source, timers:{setTimeout, clearTimeout}, random, minMs, maxMs, now() -> ms}
  function createStream(o) {
    var timers = o.timers || { setTimeout: function (f, d) { return setTimeout(f, d); }, clearTimeout: function (h) { clearTimeout(h); } };
    var now = o.now || function () { return Date.now(); };
    var handlers = {}, stateFns = [], src = null, state = "idle", lastId = null, attempt = 0, retryHandle = null;
    var resyncOnOpen = false;
    var running = false, everOpen = false, wasDown = false, lastEventTs = null, connectTs = 0, watchHandle = null;

    function setState(s) {
      if (s === state) { return; }
      state = s;
      stateFns.slice().forEach(function (fn) { try { fn(s); } catch (e) { /* a page handler must not break the stream */ } });
    }
    function dispatch(type, data, id) {
      (handlers[type] || []).slice().forEach(function (fn) { try { fn(data, id); } catch (e) { /* isolated */ } });
    }
    function alive() { lastEventTs = now(); attempt = 0; }
    function unwatch() { if (watchHandle !== null) { timers.clearTimeout(watchHandle); watchHandle = null; } }
    function watch() {
      unwatch();
      watchHandle = timers.setTimeout(function () {
        watchHandle = null;
        if (!src || !running) { return; }
        var since = lastEventTs !== null && lastEventTs > connectTs ? lastEventTs : connectTs;
        if (now() - since >= SILENT_MS) { fail(); } else { watch(); }
      }, CHECK_MS);
    }
    function listen(source, type) {
      source.addEventListener(type, function (ev) {
        if (source !== src) { return; }
        alive();
        if (ev && ev.lastEventId) { lastId = ev.lastEventId; }
        var data = parseData(ev && ev.data);
        if (data === null) { return; }
        dispatch(type, data, lastId);
      });
    }
    function connect() {
      retryHandle = null;
      if (!running) { return; }
      setState("connecting");
      var s;
      try { s = o.factory(withLastId(o.url, lastId)); } catch (e) { s = null; }
      if (!s) { fail(); return; }
      src = s;
      connectTs = now();
      s.addEventListener("ping", function () { if (s === src) { alive(); } });
      Object.keys(handlers).forEach(function (type) { listen(s, type); });
      watch();
      s.onopen = function () {
        if (s !== src) { return; }
        var reconnected = everOpen && wasDown;
        everOpen = true; wasDown = false;
        setState("open");
        if ((reconnected && !lastId) || resyncOnOpen) { resyncOnOpen = false; dispatch("resync", {}, null); }
      };
      s.onerror = function () { if (s === src) { fail(); } };
    }
    function fail() {
      unwatch();
      if (src) { try { src.close(); } catch (e) { /* ignore */ } src = null; }
      wasDown = true;
      setState("down");
      if (!running || retryHandle !== null) { return; }
      retryHandle = timers.setTimeout(connect, backoff(attempt++, o.random, o.minMs, o.maxMs));
    }
    return {
      on: function (type, fn) {
        if (type === "ping") { return function () {}; }       // internal health beat, never a page event
        if (!handlers[type]) { handlers[type] = []; if (src) { listen(src, type); } }
        handlers[type].push(fn);
        return function off() { handlers[type] = (handlers[type] || []).filter(function (f) { return f !== fn; }); };
      },
      onState: function (fn) { stateFns.push(fn); return function () { stateFns = stateFns.filter(function (f) { return f !== fn; }); }; },
      start: function () { if (running) { return; } running = true; connect(); },
      stop: function () {
        running = false;
        if (retryHandle !== null) { timers.clearTimeout(retryHandle); retryHandle = null; }
        unwatch();
        if (src) { try { src.close(); } catch (e) { /* ignore */ } src = null; }
        setState("idle");
      },
      // A hidden tab gives its connection back (the server allows few streams per account): suspend() closes it quietly, resume()
      // reopens it from the last event id and tells the pages to resync, as events may have been missed meanwhile.
      suspend: function () { if (!running) { return; } this.stop(); resyncOnOpen = true; },
      resume: function () { if (running) { return; } this.start(); },
      suspended: function () { return !running && resyncOnOpen; },
      state: function () { return state; },
      healthy: function () { return state === "open" && lastEventTs !== null && now() - lastEventTs < HEALTHY_MS; },
      lastEventTs: function () { return lastEventTs; },
      lastId: function () { return lastId; },
      attempt: function () { return attempt; }
    };
  }

  // Close `stream` after the tab has been hidden for hiddenMs; reopen it when the tab is visible again. Returns detach().
  function watchVisibility(stream, doc, hiddenMs, timers) {
    var t = timers || { setTimeout: function (f, d) { return setTimeout(f, d); }, clearTimeout: function (h) { clearTimeout(h); } };
    var handle = null;
    function onChange() {
      if (handle !== null) { t.clearTimeout(handle); handle = null; }
      if (doc.hidden) { handle = t.setTimeout(function () { handle = null; if (doc.hidden) { stream.suspend(); } }, hiddenMs); }
      else if (stream.suspended()) { stream.resume(); }
    }
    doc.addEventListener("visibilitychange", onChange);
    return function detach() { doc.removeEventListener("visibilitychange", onChange); if (handle !== null) { t.clearTimeout(handle); handle = null; } };
  }

  var api = { watchVisibility: watchVisibility, createStream: createStream, parse: parse, parseData: parseData, backoff: backoff, withLastId: withLastId,
              debounce: debounce, pollInterval: pollInterval, pollDue: pollDue, MIN_MS: MIN_MS, MAX_MS: MAX_MS, CLOSED: CLOSED,
              HEALTHY_MS: HEALTHY_MS, SILENT_MS: SILENT_MS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGEvents = api; }
})(this);
