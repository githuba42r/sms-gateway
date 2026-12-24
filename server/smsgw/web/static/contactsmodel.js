// Contacts model (Task 41), DOM-free so it runs under node (tests/web/js/contactsmodel.test.js) and in the browser
// (window.SGContacts). PRIVACY: contacts are the user's private data. They live in this module's closure (page memory)
// ONLY: nothing here, or in recipientfield.js / contactspanel.js, ever writes them to web storage (a pytest greps these
// files for it) and nothing is logged.
//
// Matching mirrors smsgw/contacts.py (the server-side ?q= search): fold = NFKD, strip marks, lower-case; a contact matches
// when (0) every query word is a prefix of a name word, (1) the query is inside the name, (2) the query's digits are inside
// a number's digits (a leading national "0" is also dropped, so 0412... finds +61412...). Ranked in that order.
(function (root) {
  "use strict";

  var MAX_SUGGESTIONS = 8, MAX_RECIPIENTS = 20, MIN_DIGITS = 6, MAX_DIGITS = 15;
  var POLL_MS = 5000, POLL_MAX_MS = 60000, MAX_PAGES = 60;

  // ---- folding / matching ----
  function fold(s) {
    s = String(s === null || s === undefined ? "" : s).normalize("NFKD").replace(/[̀-ͯ]/g, "");
    return s.toLowerCase().replace(/ß/g, "ss").split(/\s+/).filter(Boolean).join(" ");
  }
  function words(folded) { return folded.match(/[\p{L}\p{N}]+/gu) || []; }
  function digitsOf(s) { return String(s === null || s === undefined ? "" : s).replace(/\D/g, ""); }
  function queryDigits(q) {
    var d = digitsOf(q);
    if (d.length < 2) { return []; }
    return (d.charAt(0) === "0" && d.length > 2) ? [d, d.slice(1)] : [d];
  }

  // Score of one contact (with its already filtered numbers) for a prepared query, or -1.
  function prepare(q) {
    var f = fold(q);
    return { fold: f, tokens: f ? f.split(" ") : [], digits: queryDigits(q) };
  }
  function scoreName(nameFold, nameWords, pq) {
    if (pq.tokens.length && pq.tokens.every(function (t) { return nameWords.some(function (w) { return w.indexOf(t) === 0; }); })) { return 0; }
    if (pq.fold && nameFold.indexOf(pq.fold) >= 0) { return 1; }
    return -1;
  }
  function numberMatches(num, pq) {
    var d = digitsOf(num);
    return pq.digits.some(function (q) { return d.indexOf(q) >= 0; });
  }

  // Suggestions for `query`: one row per (contact, number). Name matches list all of the contact's numbers, digit matches only the
  // numbers that match. Sorted by score, then folded name, then the contact's own number order. At most `limit` rows.
  function rank(contacts, query, limit) {
    var pq = prepare(query), out = [];
    if (!pq.fold && !pq.digits.length) { return out; }
    contacts.forEach(function (c, ci) {
      if (!c.numbers || !c.numbers.length) { return; }
      var nf = c._fold !== undefined ? c._fold : fold(c.name), nw = c._words || words(nf);
      var s = scoreName(nf, nw, pq);
      if (s >= 0) {
        c.numbers.forEach(function (n, ni) { out.push({ contact: c, number: n.number, label: n.label || "", score: s, nameFold: nf, order: ci * 100 + ni }); });
      } else if (pq.digits.length) {
        c.numbers.forEach(function (n, ni) {
          if (numberMatches(n.number, pq)) { out.push({ contact: c, number: n.number, label: n.label || "", score: 2, nameFold: nf, order: ci * 100 + ni }); }
        });
      }
    });
    out.sort(function (a, b) {
      return a.score - b.score || (a.nameFold < b.nameFold ? -1 : a.nameFold > b.nameFold ? 1 : 0) || a.order - b.order;
    });
    return out.slice(0, limit || MAX_SUGGESTIONS);
  }

  // ---- number formatting / typed-number validation ----
  var TWO = /^(20|27|30|31|32|33|34|36|39|40|41|43|44|45|46|47|48|49|5[1-8]|6[0-6]|81|82|84|86|9[0-5]|98)/;
  function formatNumber(n) {
    var s = String(n || "");
    if (s.charAt(0) !== "+") { return s; }
    var d = digitsOf(s), cc = (d.charAt(0) === "1" || d.charAt(0) === "7") ? 1 : (TWO.test(d) ? 2 : 3);
    var rest = d.slice(cc), parts = [];
    while (rest.length > 4) { parts.push(rest.slice(0, 3)); rest = rest.slice(3); }
    if (rest) { parts.push(rest); }
    return "+" + d.slice(0, cc) + (parts.length ? " " + parts.join(" ") : "");
  }

  // A typed recipient: digits with an optional leading "+" (spaces, dashes, dots and brackets are ignored), 6-15 digits.
  // The server's E.164 normalisation stays authoritative; this only catches typos early.
  function validateTyped(raw) {
    var t = String(raw === null || raw === undefined ? "" : raw).trim();
    if (!t) { return { ok: false, reason: "empty" }; }
    if (/[^\d+\s().\-]/.test(t) || t.slice(1).indexOf("+") >= 0) { return { ok: false, reason: "chars" }; }
    var d = digitsOf(t);
    if (d.length < MIN_DIGITS) { return { ok: false, reason: "short" }; }
    if (d.length > MAX_DIGITS) { return { ok: false, reason: "long" }; }
    return { ok: true, value: (t.charAt(0) === "+" ? "+" : "") + d };
  }
  var REASONS = {
    empty: "Type a name or a phone number.",
    chars: "A phone number can only contain digits, spaces and a leading +. To add someone by name, pick them from the list.",
    short: "That number is too short (at least 6 digits).",
    long: "That number is too long (at most 15 digits).",
    limit: "You can send to at most 20 recipients at once.",
    duplicate: "That recipient is already in the list."
  };
  function reasonText(r) { return REASONS[r] || "That recipient is not valid."; }

  // Splits pasted/typed text on commas, semicolons and line breaks.
  function splitTyped(text) { return String(text || "").split(/[,;\n\r]+/).map(function (s) { return s.trim(); }).filter(Boolean); }

  // ---- chips ----
  // The same number typed in a different form (0412... vs +61412...) is a duplicate: compare digits without leading zeros, one
  // ending the other (the shorter at least 8 digits, so short codes are never merged by accident).
  function sameNumber(a, b) {
    var x = digitsOf(a).replace(/^0+/, ""), y = digitsOf(b).replace(/^0+/, "");
    if (!x || !y) { return false; }
    if (x === y) { return true; }
    var lo = x.length < y.length ? x : y, hi = lo === x ? y : x;
    return lo.length >= 8 && hi.slice(-lo.length) === lo;
  }
  function createChips(max) {
    var list = [], limit = max || MAX_RECIPIENTS;
    function add(chip) {   // chip: {name, value, display}
      if (!chip || !chip.value) { return { ok: false, reason: "empty" }; }
      if (list.some(function (c) { return sameNumber(c.value, chip.value); })) { return { ok: false, reason: "duplicate" }; }
      if (list.length >= limit) { return { ok: false, reason: "limit" }; }
      list.push({ name: chip.name || "", value: chip.value, display: chip.display || chip.value });
      return { ok: true, index: list.length - 1 };
    }
    function remove(i) { if (i >= 0 && i < list.length) { return list.splice(i, 1)[0]; } return null; }
    function removeLast() { return list.length ? list.pop() : null; }
    function addTyped(raw) {
      var v = validateTyped(raw);
      if (!v.ok) { return v; }
      return add({ name: "", value: v.value, display: v.value });
    }
    function addSuggestion(s) { return add({ name: s.contact.name, value: s.number, display: formatNumber(s.number) }); }
    return { add: add, addTyped: addTyped, addSuggestion: addSuggestion, remove: remove, removeLast: removeLast,
             list: function () { return list.slice(); }, values: function () { return list.map(function (c) { return c.value; }); },
             count: function () { return list.length; }, clear: function () { list.length = 0; } };
  }

  function chipLabel(c) { return c.name ? c.name + " " + c.display : c.display; }
  function removeLabel(c) { return "Remove " + chipLabel(c); }
  function suggestionCountText(n) {
    if (n === 0) { return "No matching contacts. Press Enter to use what you typed as a number."; }
    return n + (n === 1 ? " suggestion" : " suggestions") + " available. Use the up and down arrow keys to review, Enter to add.";
  }

  // ---- store: lazy load, in memory only ----
  // deps.fetchPage(query) -> Promise<{ok, status, data}> where query is e.g. "?limit=1000&cursor=..".
  function createStore(deps) {
    var contacts = [], synced = {}, devices = {}, state = "idle", promise = null, listeners = [];
    function notify() { listeners.forEach(function (fn) { fn(state); }); }
    function setState(s) { state = s; notify(); }
    function prep(c) { c._fold = fold(c.name); c._words = words(c._fold); return c; }

    function loadAll() {
      var acc = [], pages = 0, lastSynced = {};
      function next(cursor) {
        return deps.fetchPage("?limit=1000" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : "")).then(function (res) {
          if (!res || !res.ok || !res.data) { throw new Error("load failed"); }
          res.data.contacts.forEach(function (c) { acc.push(prep(c)); });
          lastSynced = res.data.synced || {};
          pages++;
          if (res.data.next_cursor && pages < MAX_PAGES) { return next(res.data.next_cursor); }
        });
      }
      setState("loading");
      return next(null).then(function () {
        contacts = acc; synced = lastSynced; setState("ready");
      }, function () { acc = []; setState("error"); promise = null; });
    }
    var self = {
      // First call loads every page once; later calls return the same promise (an error allows a retry on the next call).
      ensureLoaded: function () { if (!promise) { promise = loadAll(); } return promise; },
      reload: function () { promise = loadAll(); return promise; },
      // cheap status fetch (one contact): updates `synced` only
      refreshSynced: function () {
        return deps.fetchPage("?limit=1").then(function (res) {
          if (res && res.ok && res.data) { synced = res.data.synced || {}; notify(); }
          return synced;
        });
      },
      contacts: function () { return contacts; },
      count: function () { return contacts.length; },
      state: function () { return state; },
      synced: function () { return synced; },
      setDevices: function (list) { devices = {}; (list || []).forEach(function (d) { devices[d.id] = d.name; }); },
      deviceCount: function () { return Object.keys(devices).length; },
      deviceName: function (id) { return devices[id] || ""; },
      search: function (q, limit) { return rank(contacts, q, limit); },
      onChange: function (fn) { listeners.push(fn); },
      forgetLocal: function () { contacts = []; synced = {}; notify(); }
    };
    return self;
  }

  // ---- "last synced" text ----
  function formatWhen(ts) { return new Date(ts * 1000).toLocaleString(); }
  function syncedLine(entry) {
    if (!entry || !entry.last_complete_ts) { return ""; }
    return "Last synced " + formatWhen(entry.last_complete_ts) + " · " + entry.count + (entry.count === 1 ? " contact" : " contacts");
  }
  var EMPTY_HINT = "No contacts synced yet. Enable Contacts sync in the phone app: Settings → Contacts.";
  function statusLines(synced, names) {
    var ids = Object.keys(synced || {}).filter(function (id) { return synced[id].last_complete_ts; });
    if (!ids.length) { return [EMPTY_HINT]; }
    var multi = Object.keys(names || {}).length > 1;
    return ids.map(function (id) { return (multi && names[id] ? names[id] + ": " : "") + syncedLine(synced[id]); });
  }

  // Messages for the answer to POST /devices/<id>/contacts/sync.
  function syncAnswer(status, deviceName) {
    var d = deviceName || "the phone";
    if (status === 202) { return { kind: "waiting", text: "Asked " + d + " to send its contacts. Waiting for it to finish…" }; }
    if (status === 409) { return { kind: "error", text: d + " cannot receive push requests right now (not registered for notifications). Open the app on the phone, then try again." }; }
    if (status === 503) { return { kind: "error", text: "Push notifications are not set up on this server, so the phone cannot be asked. Ask your administrator." }; }
    if (status === 429) { return { kind: "error", text: "Too many sync requests for " + d + ". Try again in a little while." }; }
    if (status === 404) { return { kind: "error", text: "That device is no longer paired." }; }
    return { kind: "error", text: "Could not ask " + d + " to sync (error " + status + ")." };
  }

  // ---- refresh polling after "Sync" ----
  // deps: {check() -> Promise<bool done>, onDone(), onTimeout(), timers: {setTimeout, clearTimeout, now}}; checks every 5 s for up to 60 s.
  function createPoller(deps) {
    // (wrapped: calling window.setTimeout with a foreign `this` throws "Illegal invocation" in browsers)
    var timers = deps.timers || { setTimeout: function (fn, ms) { return setTimeout(fn, ms); }, clearTimeout: function (h) { clearTimeout(h); },
                                  now: function () { return Date.now(); } };
    var every = deps.every || POLL_MS, maxMs = deps.maxMs || POLL_MAX_MS, handle = null, started = 0, active = false, inflight = false, again = false;
    function schedule() { handle = timers.setTimeout(tick, every); }
    function tick() {
      handle = null;
      if (!active) { return; }
      if (inflight) { again = true; return; }       // a check is running: run one more right after it
      inflight = true;
      Promise.resolve(deps.check()).then(function (done) {
        inflight = false;
        if (!active) { return; }
        if (!done && again) { again = false; tick(); return; }
        if (done) { active = false; deps.onDone(); return; }
        if (timers.now() - started >= maxMs) { active = false; deps.onTimeout(); return; }
        schedule();
      }, function () {
        inflight = false;
        if (!active) { return; }
        if (timers.now() - started >= maxMs) { active = false; deps.onTimeout(); return; }
        schedule();
      });
    }
    return {
      start: function () { if (active) { return; } active = true; started = timers.now(); schedule(); },
      stop: function () { active = false; if (handle !== null) { timers.clearTimeout(handle); handle = null; } },
      // Task 48: check at once (a live contacts.synced event); the regular schedule continues if not done yet
      checkNow: function () { if (!active) { return; } if (handle !== null) { timers.clearTimeout(handle); handle = null; } tick(); },
      active: function () { return active; }
    };
  }

  // Did the device's snapshot complete after `baseline` (the last_complete_ts seen when Sync was pressed)?
  function syncFinished(synced, deviceId, baseline) {
    var e = synced && synced[deviceId];
    return !!(e && e.last_complete_ts && e.last_complete_ts > (baseline || 0));
  }

  var api = { fold: fold, words: words, digitsOf: digitsOf, queryDigits: queryDigits, rank: rank, formatNumber: formatNumber,
              validateTyped: validateTyped, reasonText: reasonText, splitTyped: splitTyped, sameNumber: sameNumber, createChips: createChips,
              chipLabel: chipLabel, removeLabel: removeLabel, suggestionCountText: suggestionCountText, createStore: createStore,
              syncedLine: syncedLine, statusLines: statusLines, syncAnswer: syncAnswer, createPoller: createPoller,
              syncFinished: syncFinished, EMPTY_HINT: EMPTY_HINT, MAX_SUGGESTIONS: MAX_SUGGESTIONS, MAX_RECIPIENTS: MAX_RECIPIENTS,
              POLL_MS: POLL_MS, POLL_MAX_MS: POLL_MAX_MS };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGContacts = api; }
})(this);
