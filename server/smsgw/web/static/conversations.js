(function () {
  "use strict";
  // Task 54: the Conversations page. Left: the list (GET /api/v1/conversations, newest first). Right: the selected thread, ONE stream
  // from GET /api/v1/messages (the phone's messages plus the gateway's own sends as outbound bubbles with a status, Task 53), read
  // newest page first (order=desc) and paged backwards with "load earlier". Picking a conversation swaps the thread in place and
  // pushes /conversation/<number>; /conversation/<number> renders this same page with that thread preselected. What is drawn is
  // decided in convmodel.js / threadmodel.js (node-tested); this file is the DOM glue.
  var SG = window.SG, T = window.SGThread, M = window.SGConv, C = window.SGContacts;
  var $ = function (id) { return document.getElementById(id); };
  var root = $("convs"), listEl = $("conversations"), scrollEl = $("thread-scroll"), threadEl = $("thread");
  var number = "", entries = [], older = null, sig = null, convs = [], lookup = function () { return ""; };
  var gen = 0, loading = null, again = false;       // gen: a thread switch invalidates reads that are still in flight

  function narrow() { return !!(window.matchMedia && window.matchMedia(M.NARROW_QUERY).matches); }

  // ---- list ----
  function renderList() {
    var rows = M.convRows(convs, lookup, Date.now());
    SG.clear(listEl);
    $("conv-empty").hidden = rows.length > 0;
    rows.forEach(function (r) {
      var a = SG.el("a", { class: "conv-item", href: r.path, "data-number": r.address });
      if (r.address === number) { a.setAttribute("aria-current", "true"); }
      a.appendChild(SG.el("span", { class: "conv-line" },
        SG.el("span", { class: "conv-name", text: SG.clean(r.title) }),
        SG.el("span", { class: "conv-time", title: r.when, text: r.time })));
      a.appendChild(SG.el("span", { class: "conv-line muted" },
        SG.el("span", { class: "conv-sub", text: SG.clean(r.subtitle) }),
        SG.el("span", { class: "conv-count", text: r.countText })));
      listEl.appendChild(SG.el("li", {}, a));
    });
  }

  function loadList() {
    return SG.api("GET", "/api/v1/conversations").then(function (res) {
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not load conversations: " + SG.errorText(res)); } return; }
      convs = res.data.conversations || [];
      renderList();
    });
  }

  // ---- thread ----
  function renderHead() {
    var name = lookup(number);
    $("peer").textContent = SG.clean(name || number);
    var sub = $("peer-sub");
    sub.textContent = name ? SG.clean(number) : "";
    sub.hidden = !name;
  }

  function bubble(m) {
    var meta = SG.el("div", { class: "meta" });
    if (T.isJob(m)) {
      var s = T.statusInfo(m);
      meta.appendChild(SG.el("span", { class: "job-status " + s.state }, SG.icon(s.icon), " ", SG.el("span", { class: "job-label", text: SG.clean(s.label) })));
      meta.appendChild(document.createTextNode(" - "));
    }
    meta.appendChild(SG.el("time", { datetime: new Date(m.ts_ms).toISOString(), title: M.fullStamp(m.ts_ms), text: M.timeOfDay(m.ts_ms) }));
    return SG.el("li", { class: T.cssClass(m), "data-id": m.id }, SG.el("div", { class: "body", text: SG.clean(m.body) }), meta);
  }

  // Redraw only when something drawn changed. keepFrom: "bottom" keeps the view pinned to the newest message when it was there
  // (or on the first draw); "earlier" keeps the same messages in view after older ones were put above them.
  function render(mode) {
    var s = number + "|" + M.signature(entries);
    $("thread-empty").hidden = entries.length > 0;
    $("load-earlier-row").hidden = !older;
    if (s === sig) { return; }
    var wasBottom = sig === null || scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 80;
    var oldHeight = scrollEl.scrollHeight;
    sig = s;
    SG.clear(threadEl);
    M.groupByDay(entries, Date.now()).forEach(function (g) {
      threadEl.appendChild(SG.el("li", { class: "day-head" }, SG.el("h3", { text: g.label })));
      g.items.forEach(function (m) { threadEl.appendChild(bubble(m)); });
    });
    if (mode === "earlier") { scrollEl.scrollTop += scrollEl.scrollHeight - oldHeight; }
    else if (wasBottom) { scrollEl.scrollTop = scrollEl.scrollHeight; }
  }

  function fetchPage(cursor) {
    var q = "?conversation=" + encodeURIComponent(number) + "&order=desc&limit=" + M.PAGE + (cursor ? "&after=" + encodeURIComponent(cursor) : "");
    return SG.api("GET", "/api/v1/messages" + q).then(function (res) {
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not load messages: " + SG.errorText(res)); } return null; }
      return res.data;
    });
  }

  // The newest page: the first read of a thread, and every refresh (live event / poll). It is merged by id into what is already
  // shown, so earlier pages stay and a job's changing state updates in place.
  function loadNewest() {
    if (!number) { return Promise.resolve(); }
    if (loading) { again = true; return loading; }
    var g = gen;
    loading = fetchPage(null).then(function (data) {
      if (g !== gen || !data) { return; }
      var known = {};
      entries.forEach(function (e) { known[e.id] = true; });
      var gap = entries.length && data.next_cursor && !data.messages.some(function (e) { return known[e.id]; });
      if (!entries.length || gap) { entries = []; older = data.next_cursor; }     // first read, or more than a page arrived meanwhile
      entries = M.merge(entries, data.messages);
      render("bottom");
    }).then(function () { loading = null; if (again) { again = false; loadNewest(); } }, function () { loading = null; });
    return loading;
  }

  function loadEarlier() {
    if (!older) { return; }
    var g = gen, btn = $("load-earlier");
    SG.setBusy(btn, true, "Loading earlier messages");
    fetchPage(older).then(function (data) {
      SG.setBusy(btn, false);
      if (g !== gen || !data) { return; }
      older = data.next_cursor;
      entries = M.merge(entries, data.messages);
      render("earlier");
    });
  }

  // ---- selection / history ----
  function show(n, push) {
    gen++; again = false;
    number = n; entries = []; older = null; sig = null;
    SG.clear(threadEl);
    var open = !!n;
    $("conv-open").hidden = !open;
    $("conv-none").hidden = open;
    root.setAttribute("data-view", open ? "thread" : "list");
    if (push) { window.history.pushState({ n: n }, "", M.pathFor(n)); }
    renderList();
    if (open) {
      renderHead();
      $("thread-empty").hidden = true; $("load-earlier-row").hidden = true;
      loading = null;
      loadNewest();
      if (narrow()) { $("peer").focus(); }
    }
  }

  listEl.addEventListener("click", function (ev) {
    var a = ev.target.closest ? ev.target.closest("a.conv-item") : null;
    if (!a || ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) { return; }   // modified clicks open the link itself
    ev.preventDefault();
    if (a.getAttribute("data-number") !== number) { show(a.getAttribute("data-number"), true); }
    else { root.setAttribute("data-view", "thread"); }
  });
  $("conv-back").addEventListener("click", function () { show("", true); var first = listEl.querySelector("a"); if (first && narrow()) { first.focus(); } });
  $("load-earlier").addEventListener("click", loadEarlier);
  window.addEventListener("popstate", function () { show(M.numberFromPath(window.location.pathname), false); });

  // ---- contacts: a name for a number when the phone's contacts are synced (kept in page memory only, as on the Messages page) ----
  var store = C.createStore({ fetchPage: function (q) { return SG.api("GET", "/api/v1/contacts" + q); } });
  store.onChange(function () {
    lookup = M.nameIndex(store.contacts());
    renderList();
    if (number) { renderHead(); }
  });
  store.ensureLoaded();

  window.SGCompose.mount({ number: function () { return number; }, onJob: function () { loadNewest(); loadList(); } });

  // ---- live: message.new (phone upload) and job.updated (queued/leased/sent/delivered/failed) re-read the list and the open
  // thread through the API. Without EventSource SG.live.on is a no-op: jobs in flight are polled every 4 s, the rest on the slow
  // safety poll.
  var lastLoad = Date.now();
  function refresh() { lastLoad = Date.now(); loadList(); loadNewest(); }
  var soon = SG.live.debounce(refresh, 300);
  ["message.new", "job.updated", "resync"].forEach(function (t) { SG.live.on(t, soon); });
  SG.live.on("contacts.synced", function () { store.reload(); });
  SG.poll(function () { if (SG.live.pollDue(lastLoad)) { refresh(); } }, 5000);      // Task 50: 15 s while the stream is down, 60 s healthy
  SG.poll(function () { if (T.hasActive(entries)) { loadNewest(); } }, 4000);

  loadList();
  show(document.body.dataset.number || M.numberFromPath(window.location.pathname), false);
})();
