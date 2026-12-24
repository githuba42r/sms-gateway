// Live updates (Task 48): a DOM-free model of the GET /api/v1/events (Server-Sent Events) client. Runs under node
// (tests/web/js/events.test.js) and in the browser (window.SGEvents; static/live.js gives pages SG.live.on(...)).
//
// createStream(o) wraps EventSource-like sources made by o.factory(url):
//  * typed events are dispatched to on(type, fn) handlers as fn(data, id); data is the parsed JSON object (frames whose data is
//    not a JSON object are ignored);
//  * on ANY error the source is closed and a new one is opened after a backoff (1 s, 2 s, 4 s ... 60 s, with jitter), carrying the
//    last seen id as ?last_event_id= (a fresh EventSource cannot set the Last-Event-ID header). The server replays what was missed
//    or sends `resync`; if no id was seen yet, a reconnect is dispatched as `resync` (the page reloads what it shows);
//  * nothing is logged: a flaky connection must not fill the console.
(function (root) {
  "use strict";

  var MIN_MS = 1000, MAX_MS = 60000, CLOSED = 2;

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

  function debounce(fn, ms, timers) {
    var t = timers || { setTimeout: function (f, d) { return setTimeout(f, d); }, clearTimeout: function (h) { clearTimeout(h); } };
    var handle = null;
    return function () {
      if (handle !== null) { t.clearTimeout(handle); }
      handle = t.setTimeout(function () { handle = null; fn(); }, ms);
    };
  }

  // o: {url, factory(url) -> source, timers:{setTimeout, clearTimeout}, random, minMs, maxMs}
  function createStream(o) {
    var timers = o.timers || { setTimeout: function (f, d) { return setTimeout(f, d); }, clearTimeout: function (h) { clearTimeout(h); } };
    var handlers = {}, stateFns = [], src = null, state = "idle", lastId = null, attempt = 0, retryHandle = null;
    var running = false, everOpen = false, wasDown = false;

    function setState(s) {
      if (s === state) { return; }
      state = s;
      stateFns.slice().forEach(function (fn) { try { fn(s); } catch (e) { /* a page handler must not break the stream */ } });
    }
    function dispatch(type, data, id) {
      (handlers[type] || []).slice().forEach(function (fn) { try { fn(data, id); } catch (e) { /* isolated */ } });
    }
    function listen(source, type) {
      source.addEventListener(type, function (ev) {
        if (source !== src) { return; }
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
      Object.keys(handlers).forEach(function (type) { listen(s, type); });
      s.onopen = function () {
        if (s !== src) { return; }
        attempt = 0;
        var reconnected = everOpen && wasDown;
        everOpen = true; wasDown = false;
        setState("open");
        if (reconnected && !lastId) { dispatch("resync", {}, null); }
      };
      s.onerror = function () { if (s === src) { fail(); } };
    }
    function fail() {
      if (src) { try { src.close(); } catch (e) { /* ignore */ } src = null; }
      wasDown = true;
      setState("down");
      if (!running || retryHandle !== null) { return; }
      retryHandle = timers.setTimeout(connect, backoff(attempt++, o.random, o.minMs, o.maxMs));
    }
    return {
      on: function (type, fn) {
        if (!handlers[type]) { handlers[type] = []; if (src) { listen(src, type); } }
        handlers[type].push(fn);
        return function off() { handlers[type] = (handlers[type] || []).filter(function (f) { return f !== fn; }); };
      },
      onState: function (fn) { stateFns.push(fn); return function () { stateFns = stateFns.filter(function (f) { return f !== fn; }); }; },
      start: function () { if (running) { return; } running = true; connect(); },
      stop: function () {
        running = false;
        if (retryHandle !== null) { timers.clearTimeout(retryHandle); retryHandle = null; }
        if (src) { try { src.close(); } catch (e) { /* ignore */ } src = null; }
        setState("idle");
      },
      state: function () { return state; },
      lastId: function () { return lastId; },
      attempt: function () { return attempt; }
    };
  }

  var api = { createStream: createStream, parse: parse, parseData: parseData, backoff: backoff, withLastId: withLastId,
              debounce: debounce, MIN_MS: MIN_MS, MAX_MS: MAX_MS, CLOSED: CLOSED };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGEvents = api; }
})(this);
