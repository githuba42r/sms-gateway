// Live contact updates while the popup is open (spec 2026-12-26 section 8.3): GET /api/v1/events read with fetch + ReadableStream
// (the browser's built-in SSE client cannot send the key-proof headers). The server sends an extension token only contacts.synced / contacts.changed
// (plus ping and, after a gap, resync). This file is network-free: client.openEvents(signal) does the request.
(function (root) {
  "use strict";

  // An SSE parser (WHATWG "event stream interpretation"): lines end in CRLF, LF or CR (a CR at the end of one chunk and the LF
  // at the start of the next are one line end), ":" lines are comments (keepalives), "field: value" drops one leading space,
  // data lines join with "\n", a blank line dispatches, a block without data dispatches nothing, a leading BOM is ignored.
  // onEvent({event, data, id}); id is the last event id seen (it persists across events, as in the spec).
  function parser(onEvent) {
    var buf = "", data = null, type = "", lastId = "", sawCR = false, first = true, dec = null;
    function line(l) {
      if (l === "") {
        if (data !== null) { onEvent({ event: type || "message", data: data.replace(/\n$/, ""), id: lastId }); }
        data = null; type = "";
        return;
      }
      if (l.charAt(0) === ":") { return; }
      var i = l.indexOf(":"), field = i < 0 ? l : l.slice(0, i), value = i < 0 ? "" : l.slice(i + 1);
      if (value.charAt(0) === " ") { value = value.slice(1); }
      if (field === "data") { data = (data === null ? "" : data) + value + "\n"; }
      else if (field === "event") { type = value; }
      else if (field === "id") { if (value.indexOf("\u0000") < 0) { lastId = value; } }
      // "retry" and unknown fields: ignored (the reconnect delay is ours, see backoff)
    }
    function push(chunk) {
      if (typeof chunk !== "string") { dec = dec || new TextDecoder("utf-8"); chunk = dec.decode(chunk, { stream: true }); }
      if (first && chunk.length) { first = false; if (chunk.charCodeAt(0) === 0xfeff) { chunk = chunk.slice(1); } }
      if (sawCR && chunk.charAt(0) === "\n") { chunk = chunk.slice(1); }
      sawCR = false;
      buf += chunk;
      var start = 0;
      for (var j = 0; j < buf.length; j++) {
        var ch = buf.charAt(j);
        if (ch === "\r" || ch === "\n") {
          line(buf.slice(start, j));
          if (ch === "\r") { if (j + 1 < buf.length) { if (buf.charAt(j + 1) === "\n") { j++; } } else { sawCR = true; } }
          start = j + 1;
        }
      }
      buf = buf.slice(start);
    }
    // the stream ended: an unterminated block is discarded (spec); a fresh parser is used for the next connection
    function end() { buf = ""; data = null; type = ""; }
    return { push: push, end: end, lastId: function () { return lastId; } };
  }

  // Reconnect delay for the attempt-th consecutive failure: base * 2^attempt capped at cap, times a jitter in [0.5, 1).
  function backoff(attempt, opts, random) {
    opts = opts || {};
    var base = opts.baseMs || 1000, cap = opts.capMs || 60000, r = (random || Math.random)();
    return Math.round(Math.min(cap, base * Math.pow(2, Math.max(0, attempt))) * (0.5 + r * 0.5));
  }

  // These answers mean the stream cannot work for this token or server: stop, the rest of the popup carries on.
  function unavailable(e) {
    if (!e || e.kind === "setup" || e.kind === "rebind" || e.kind === "keystore") { return true; }
    return e.status === 401 || e.status === 403 || e.status === 404 || e.status === 405;
  }

  // Hold the stream until stop(). opts: {open(signal) -> Promise<Response>, onEvent(ev), onConnect(n) (n = connection count, 1
  // first), onUnavailable(err), baseMs, capMs, idleMs (no byte for that long = a dead stream: reconnect), stableMs (a connection
  // that lived that long resets the backoff), random, setTimeout, clearTimeout, now}. -> {stop(), done: Promise}
  function start(opts) {
    var st = opts.setTimeout || setTimeout, ct = opts.clearTimeout || clearTimeout, now = opts.now || Date.now;
    var idleMs = opts.idleMs || 45000, stableMs = opts.stableMs || 30000;
    var master = new AbortController(), stopped = false, attempt = 0, connects = 0, wake = null;

    function sleep(ms) {
      return new Promise(function (ok) { var t = st(function () { wake = null; ok(); }, ms); wake = function () { ct(t); wake = null; ok(); }; });
    }
    async function connection() {
      var conn = new AbortController(), onStop = function () { conn.abort(); }, idle = null;
      master.signal.addEventListener("abort", onStop);
      function arm() { if (idle) { ct(idle); } idle = st(function () { conn.abort(); }, idleMs); }
      try {
        arm();   // a request that never answers counts as a dead stream too
        var res = await opts.open(conn.signal);
        connects++; var since = now();
        if (opts.onConnect) { opts.onConnect(connects); }
        var p = parser(function (ev) { if (!stopped && opts.onEvent) { opts.onEvent(ev); } }), reader = res.body.getReader();
        arm();
        for (;;) {
          var r = await reader.read();
          if (r.done || stopped) { break; }
          arm(); p.push(r.value);
        }
        p.end();
        try { reader.cancel(); } catch (e) { /* already closed */ }
        if (now() - since >= stableMs) { attempt = 0; }
        return null;
      } catch (e) {
        return e;
      } finally {
        if (idle) { ct(idle); }
        master.signal.removeEventListener("abort", onStop);
      }
    }
    var done = (async function () {
      while (!stopped) {
        var err = await connection();
        if (stopped) { break; }
        if (err && unavailable(err)) { if (opts.onUnavailable) { opts.onUnavailable(err); } break; }
        await sleep(backoff(attempt++, opts, opts.random));
      }
    })();
    return {
      stop: function () { if (stopped) { return; } stopped = true; master.abort(); if (wake) { wake(); } },
      done: done,
      stopped: function () { return stopped; }
    };
  }

  var api = { parser: parser, backoff: backoff, start: start, unavailable: unavailable };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGLive = api; }
})(typeof self !== "undefined" ? self : this);
