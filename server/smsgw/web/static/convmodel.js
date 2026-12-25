// DOM-free model of the Conversations page (Task 54; tests/web/js/convmodel.test.js): the two-pane list/thread layout is drawn by
// conversations.js, everything that decides WHAT is drawn lives here. Times are LOCAL (the browser's zone); `now` is passed in so
// the day headings ("Today", "Yesterday") are testable. Per-entry job status and ordering come from threadmodel.js (SGThread).
(function (root) {
  "use strict";

  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var NARROW_QUERY = "(max-width: 700px)";     // at or below this the page is list-then-thread (keep in step with app.css)
  var PAGE = 50;                               // entries per request (the newest page, then each "load earlier")

  function T() { return (typeof module !== "undefined" && module.exports) ? require("./threadmodel.js") : root.SGThread; }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function dayStart(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); }
  function dayDiff(ts, now) {          // whole local calendar days between ts and now (0 = same day); DST-safe via rounding
    return Math.round((dayStart(new Date(now)) - dayStart(new Date(ts))) / 86400000);
  }

  function timeOfDay(ts) { var d = new Date(ts); return pad(d.getHours()) + ":" + pad(d.getMinutes()); }
  function dateText(ts, now) {         // "Mon 21 Dec", with the year when it is not this year
    var d = new Date(ts), s = DAYS[d.getDay()] + " " + d.getDate() + " " + MONTHS[d.getMonth()];
    return d.getFullYear() === new Date(now).getFullYear() ? s : s + " " + d.getFullYear();
  }
  // The tooltip of a message time: weekday, date with year, time with seconds.
  function fullStamp(ts) {
    var d = new Date(ts);
    return DAYS[d.getDay()] + " " + d.getDate() + " " + MONTHS[d.getMonth()] + " " + d.getFullYear() + ", " + timeOfDay(ts) + ":" + pad(d.getSeconds());
  }
  function dayLabel(ts, now) {
    var n = dayDiff(ts, now);
    return n === 0 ? "Today" : n === 1 ? "Yesterday" : dateText(ts, now);
  }
  function dayKey(ts) { var d = new Date(ts); return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }

  // The short time in a conversation-list row: today the clock time, yesterday the word, within the week the weekday, else the date.
  function listTime(ts, now) {
    if (!ts) { return ""; }
    var n = dayDiff(ts, now);
    if (n === 0) { return timeOfDay(ts); }
    if (n === 1) { return "Yesterday"; }
    if (n > 1 && n < 7) { return DAYS[new Date(ts).getDay()]; }
    var d = new Date(ts), s = d.getDate() + " " + MONTHS[d.getMonth()];
    return d.getFullYear() === new Date(now).getFullYear() ? s : s + " " + d.getFullYear();
  }

  // [{key, label, items}]: consecutive entries of one local day under one heading (entries already oldest first).
  function groupByDay(entries, now) {
    var out = [];
    entries.forEach(function (e) {
      var k = dayKey(e.ts_ms), last = out[out.length - 1];
      if (!last || last.key !== k) { last = { key: k, label: dayLabel(e.ts_ms, now), items: [] }; out.push(last); }
      last.items.push(e);
    });
    return out;
  }

  // Entries are keyed by id: `incoming` (a fresher read of the newest page) replaces what is known, older pages stay.
  function merge(known, incoming) {
    var by = {};
    known.forEach(function (e) { by[e.id] = e; });
    incoming.forEach(function (e) { by[e.id] = e; });
    return T().sorted(Object.keys(by).map(function (k) { return by[k]; }));
  }
  // Changes whenever anything drawn for the thread changes (ids, job state/segments).
  function signature(entries) {
    var t = T();
    return entries.map(function (e) { return e.id + ":" + t.signature(e); }).join(",");
  }

  // ---- routes ----
  function pathFor(number) { return number ? "/conversation/" + encodeURIComponent(number) : "/conversations"; }
  // "/conversation/%2B614..." -> "+614..."; anything else (the list page) -> "".
  function numberFromPath(pathname) {
    var m = /^\/conversation\/(.+)$/.exec(pathname || "");
    if (!m) { return ""; }
    try { return decodeURIComponent(m[1]); } catch (e) { return ""; }
  }

  // ---- contact names ----
  function isPhone(address) { return /^\+?[0-9]{6,15}$/.test(String(address || "").replace(/[\s-]/g, "")); }
  // lookup(address) -> contact name or "". Matches on the digits of the number (a synced contact number is E.164, so is a
  // conversation's address); a free-form sender id (letters) never matches. `contacts` is the SGContacts store's list.
  function nameIndex(contacts) {
    var by = {};
    (contacts || []).forEach(function (c) {
      if (!c.name) { return; }
      (c.numbers || []).forEach(function (n) {
        var d = String(n.number || "").replace(/\D/g, "");
        if (d && !by[d]) { by[d] = c.name; }
      });
    });
    return function (address) {
      if (!isPhone(address)) { return ""; }
      return by[String(address).replace(/\D/g, "")] || "";
    };
  }

  // One row of the conversation list. title = name when known else the number; subtitle = the number only when a name is shown.
  function convRow(c, lookup, now) {
    var name = lookup ? lookup(c.address) : "";
    return { address: c.address, title: name || c.address, subtitle: name ? c.address : "", time: listTime(c.last_ts_ms, now),
             when: c.last_ts_ms ? fullStamp(c.last_ts_ms) : "", count: c.count, countText: c.count + (c.count === 1 ? " message" : " messages"),
             path: pathFor(c.address) };
  }
  function convRows(convs, lookup, now) { return (convs || []).map(function (c) { return convRow(c, lookup, now); }); }

  var api = { timeOfDay: timeOfDay, fullStamp: fullStamp, dayLabel: dayLabel, dayKey: dayKey, listTime: listTime, groupByDay: groupByDay,
              merge: merge, signature: signature, pathFor: pathFor, numberFromPath: numberFromPath, nameIndex: nameIndex, convRow: convRow,
              convRows: convRows, NARROW_QUERY: NARROW_QUERY, PAGE: PAGE };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGConv = api; }
})(this);
