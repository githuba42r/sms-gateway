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
  function entrySignature(e) { return e.id + ":" + T().signature(e) + (e.starred ? "*" : ""); }
  function signature(entries) { return entries.map(entrySignature).join(","); }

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
             path: pathFor(c.address), unread: c.unread || 0, unreadText: (c.unread || 0) > 99 ? "99+" : String(c.unread || 0),
             unreadLabel: (c.unread || 0) + ((c.unread || 0) === 1 ? " unread message" : " unread messages") };
  }
  function convRows(convs, lookup, now) { return (convs || []).map(function (c) { return convRow(c, lookup, now); }); }

  // ---- deleting a message (Task 55): from the gateway only; the phone keeps its own copy ----
  var DELETE_TITLE = "Delete message?";
  var DELETE_COPY = "Delete this message? It is removed from the gateway and this web app. The copy on your phone is not deleted.";
  var DELETED_FLASH = "Message deleted from the gateway. The copy on your phone was not deleted.";
  function deleteRequest(id) { return { method: "DELETE", path: "/api/v1/messages/" + encodeURIComponent(id), body: { confirm: "delete" } }; }
  // The thread without entry `id` (a new array; the same one when it is not in it).
  function removeEntry(entries, id) {
    var out = entries.filter(function (e) { return e.id !== id; });
    return out.length === entries.length ? entries : out;
  }
  // The conversation list after one entry of `address` was deleted. `left` = entries still in the thread (oldest first),
  // `hasOlder` = more history exists on the server. An emptied conversation (nothing left and nothing older) is dropped; else the
  // count goes down and, when the newest entry was the one deleted and it is known, the last time follows.
  function afterDelete(convs, address, left, hasOlder) {
    var out = [];
    (convs || []).forEach(function (c) {
      if (c.address !== address) { out.push(c); return; }
      if (!left.length && !hasOlder) { return; }
      var n = Object.assign({}, c, { count: Math.max(0, c.count - 1) });
      if (left.length && !hasOlder) { n.last_ts_ms = left[left.length - 1].ts_ms; }
      out.push(n);
    });
    return out;
  }

  // ---- unread (Task 56): read state is server-side; the list carries `unread` (inbound messages newer than the read marker) ----
  function unreadOf(convs, address) {
    for (var i = 0; i < (convs || []).length; i++) { if (convs[i].address === address) { return convs[i].unread || 0; } }
    return 0;
  }
  // Opening a conversation (or a message arriving in the open one) marks it read: true while the list still shows unread for it.
  function needsRead(convs, address) { return !!address && unreadOf(convs, address) > 0; }
  // The list with `address` shown as read (a new array; the same one when nothing changed).
  function withRead(convs, address) {
    var hit = false, out = (convs || []).map(function (c) {
      if (c.address !== address || !c.unread) { return c; }
      hit = true;
      return Object.assign({}, c, { unread: 0 });
    });
    return hit ? out : convs;
  }
  function readRequest(address) { return { method: "POST", path: "/api/v1/conversations/read", body: { address: address } }; }

  // ---- context menus (Task 56) ----
  // The age presets of "delete older than"; the server accepts exactly these `days` (anything else is 422 bad_days).
  var PRESETS = [{ days: 7, label: "7 days" }, { days: 30, label: "30 days" }, { days: 90, label: "3 months" },
                 { days: 180, label: "6 months" }, { days: 365, label: "1 year" }];
  var DIRECT_PRESETS = 3;                      // the first three sit in the menu itself, the longer ones under "Delete older than..."
  function olderItem(p) { return { id: "older:" + p.days, label: "Delete older than " + p.label, icon: "trash", danger: true }; }
  function convMenuItems(c) {
    return [
      { id: "read", label: "Mark all read", icon: "circle-check", disabled: !(c && c.unread > 0) },
      { id: "delete-all", label: "Delete all", icon: "trash", danger: true }
    ].concat(PRESETS.slice(0, DIRECT_PRESETS).map(olderItem), [
      { id: "older-more", label: "Delete older than...", icon: "trash", danger: true, submenu: PRESETS.slice(DIRECT_PRESETS).map(olderItem) }]);
  }
  function msgMenuItems(entry) {
    var on = !!(entry && entry.starred);
    return [{ id: "star", label: on ? "Remove star" : "Star", icon: "star" }, { id: "delete", label: "Delete", icon: "trash", danger: true }];
  }
  function presetLabel(days) {
    for (var i = 0; i < PRESETS.length; i++) { if (PRESETS[i].days === days) { return PRESETS[i].label; } }
    return days + " days";
  }
  // An item id of the conversation menu -> what it does.
  function parseAction(id) {
    if (id === "read") { return { type: "read" }; }
    if (id === "delete-all") { return { type: "delete", scope: "all", days: null }; }
    var m = /^older:(\d+)$/.exec(id || "");
    if (m && PRESETS.some(function (p) { return p.days === +m[1]; })) { return { type: "delete", scope: "older_than_days", days: +m[1] }; }
    return null;
  }

  // Bulk delete of a conversation: always a dry run first (the counts), then the real call with confirm.
  var BULK_NOTE = "They are removed from the gateway and this web app. The copy on your phone is not deleted.";
  function bulkRequest(address, action, dry) {
    var b = { address: address, scope: action.scope, dry_run: !!dry };
    if (action.scope === "older_than_days") { b.days = action.days; }
    if (!dry) { b.confirm = "delete"; }
    return { method: "POST", path: "/api/v1/conversations/delete", body: b };
  }
  function bulkTitle(action) {
    return action.scope === "all" ? "Delete all messages?" : "Delete messages older than " + presetLabel(action.days) + "?";
  }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }
  function keptText(c) {
    var s = "";
    if (c.kept_starred) { s += ", " + c.kept_starred + " starred " + (c.kept_starred === 1 ? "message" : "messages") + " kept"; }
    if (c.skipped_active) { s += ", " + plural(c.skipped_active, "message still being sent is", "messages still being sent are") + " skipped"; }
    return s;
  }
  // The text of the confirm panel from the dry-run counts {deleted, kept_starred, skipped_active}.
  function bulkCopy(name, c) {
    var who = name ? " with " + name : "";
    if (!c.deleted) {
      return "Nothing to delete in the conversation" + who + (c.kept_starred || c.skipped_active ? keptText(c).replace(/^, /, " (") + ")" : "") + ".";
    }
    return plural(c.deleted, "message", "messages") + " will be deleted from the conversation" + who + keptText(c) + ". " + BULK_NOTE;
  }
  function bulkDone(c) {
    return "Deleted " + plural(c.deleted, "message", "messages") + " from the gateway" +
      (c.kept_starred ? "; " + c.kept_starred + " starred kept" : "") + ". The copy on your phone was not deleted.";
  }

  // ---- stars ----
  function starRequest(id, on) { return { method: on ? "PUT" : "DELETE", path: "/api/v1/messages/" + encodeURIComponent(id) + "/star" }; }
  function setStarred(entries, id, on) {
    var hit = false, out = entries.map(function (e) {
      if (e.id !== id || !!e.starred === !!on) { return e; }
      hit = true;
      return Object.assign({}, e, { starred: !!on });
    });
    return hit ? out : entries;
  }
  var DELETE_COPY_STARRED = "This message is starred. " + DELETE_COPY;
  function deleteCopy(entry) { return entry && entry.starred ? DELETE_COPY_STARRED : DELETE_COPY; }

  var api = { unreadOf: unreadOf, needsRead: needsRead, withRead: withRead, readRequest: readRequest, PRESETS: PRESETS,
              convMenuItems: convMenuItems, msgMenuItems: msgMenuItems, parseAction: parseAction, bulkRequest: bulkRequest, bulkTitle: bulkTitle,
              bulkCopy: bulkCopy, bulkDone: bulkDone, BULK_NOTE: BULK_NOTE, starRequest: starRequest, setStarred: setStarred, deleteCopy: deleteCopy,
              DELETE_COPY_STARRED: DELETE_COPY_STARRED, DELETE_TITLE: DELETE_TITLE, DELETE_COPY: DELETE_COPY, DELETED_FLASH: DELETED_FLASH, deleteRequest: deleteRequest,
              removeEntry: removeEntry, afterDelete: afterDelete, timeOfDay: timeOfDay, fullStamp: fullStamp, dayLabel: dayLabel, dayKey: dayKey, listTime: listTime, groupByDay: groupByDay,
              merge: merge, signature: signature, entrySignature: entrySignature, pathFor: pathFor, numberFromPath: numberFromPath, nameIndex: nameIndex, convRow: convRow,
              convRows: convRows, NARROW_QUERY: NARROW_QUERY, PAGE: PAGE };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGConv = api; }
})(this);
