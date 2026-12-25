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
    // Task 55: icon-only trash (hover/focus on a pointer device, always shown on touch: app.css)
    meta.appendChild(SG.iconButton({ icon: "trash", label: "Delete message", kind: "subtle", cls: "msg-del",
      onclick: function (ev) { askDelete(m.id, ev.currentTarget); } }));
    var mms = window.SGMms ? window.SGMms.decorate(m, window.SGAttach.sender(m, lookup)) : null;     // MMS: subject, group line, attachments
    return SG.el("li", { class: T.cssClass(m) + (mms ? " mms" : ""), "data-id": m.id }, mms && mms.head,
      SG.el("div", { class: "body", text: SG.clean(m.body) }), mms && mms.attachments, meta);
  }

  // ---- delete one message (Task 55): confirm panel, then DELETE; the phone's own copy is never touched ----
  var del = { id: null, btn: null }, panel = $("msgdel-panel"), delOk = $("msgdel-confirm"), delNo = $("msgdel-cancel");
  function marked() { Array.prototype.forEach.call(threadEl.querySelectorAll("li.msg"), function (li) { li.classList.toggle("del-target", li.getAttribute("data-id") === del.id); }); }
  function askDelete(id, btn) { del.id = id; del.btn = btn; panel.hidden = false; marked(); panel.focus(); }
  function closeDelete(focus) {
    var id = del.id, b = del.btn;
    del.id = null; del.btn = null; panel.hidden = true; marked();
    if (!focus) { return; }
    if (!b || !document.body.contains(b)) {            // the thread was redrawn meanwhile: find the same message's button again
      b = id ? threadEl.querySelector('li[data-id="' + id + '"] .msg-del') : null;
    }
    (b || $("peer")).focus();
  }
  function gone(id) {      // one entry left the thread (deleted here, or in another tab): drop it, fix the list, keep the view
    var had = entries.length;
    entries = M.removeEntry(entries, id);
    if (entries.length === had) { return; }
    convs = M.afterDelete(convs, number, entries, !!older);
    renderList();
    render("bottom");
  }
  delNo.addEventListener("click", function () { closeDelete(true); });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && del.id) { closeDelete(true); } });
  delOk.addEventListener("click", function () {
    var id = del.id, req = id && M.deleteRequest(id);
    if (!req) { return; }
    SG.setBusy(delOk, true, "Deleting the message");
    SG.api(req.method, req.path, req.body).then(function (res) {
      SG.setBusy(delOk, false);
      if (!res.ok && res.status !== 404) { if (res.status !== 0) { SG.flash("Could not delete the message: " + SG.errorText(res)); } return; }
      var here = number;       // the live event (another tab, or this very deletion) may already have closed the panel / dropped the entry
      if (del.id === id) { closeDelete(false); }
      gone(id);
      if (res.ok) { SG.flash(M.DELETED_FLASH, "ok"); SG.announce(M.DELETED_FLASH); }
      if (number !== here) { return; }
      if (!entries.length && !older) { show("", true); } else { $("peer").focus(); }
      loadList();
    });
  });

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
    marked();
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
    if (del.id) { closeDelete(false); }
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

  window.SGCompose.mount(window.SGMms.composeOptions({ number: function () { return number; }, onJob: function () { loadNewest(); loadList(); } }));
  // MMS: drop files on the open thread or on a conversation row (opens it with the files attached), lightbox over the thread
  window.SGMms.mount({ number: function () { return number; }, entries: function () { return entries; }, list: listEl,
                       lookup: function (n) { return lookup(n); },
                       open: function (n) { if (n !== number) { show(n, true); } else { root.setAttribute("data-view", "thread"); } } });

  // ---- live: message.new (phone upload) and job.updated (queued/leased/sent/delivered/failed) re-read the list and the open
  // thread through the API. Without EventSource SG.live.on is a no-op: jobs in flight are polled every 4 s, the rest on the slow
  // safety poll.
  var lastLoad = Date.now();
  function refresh() { lastLoad = Date.now(); loadList(); loadNewest(); }
  var soon = SG.live.debounce(refresh, 300);
  ["message.new", "job.updated", "message.updated"].forEach(function (t) { SG.live.on(t, soon); });     // message.updated: MMS parts arrived
  // Task 55: a deletion in another tab. The newest-page merge never removes anything, so drop the entry here; `resync` (events
  // missed) rebuilds the open thread from the newest page instead, for the same reason.
  SG.live.on("message.deleted", function (d) { if (d && d.id) { if (del.id === d.id) { closeDelete(false); } gone(d.id); } soon(); });
  SG.live.on("resync", function () {
    if (number) { gen++; again = false; loading = null; entries = []; older = null; sig = null; }
    soon();
  });
  SG.live.on("contacts.synced", function () { store.reload(); });
  SG.poll(function () { if (SG.live.pollDue(lastLoad)) { refresh(); } }, 5000);      // Task 50: 15 s while the stream is down, 60 s healthy
  SG.poll(function () { if (T.hasActive(entries)) { loadNewest(); } }, 4000);

  loadList();
  show(document.body.dataset.number || M.numberFromPath(window.location.pathname), false);
})();
