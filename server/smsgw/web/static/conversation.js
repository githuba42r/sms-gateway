(function () {
  "use strict";
  // Task 53: the thread is ONE stream from GET /api/v1/messages: the phone's messages plus the gateway's own sends (jobs) as
  // outbound bubbles with a status. It is re-read in full (keyed by id, bubbles updated in place) because a job changes after it
  // was first listed and a new job can sort before the newest phone message (second-resolution job time).
  var SG = window.SG, T = window.SGThread, number = document.body.dataset.number;
  var thread = document.getElementById("thread"), shown = {}, entries = [], loading = null, again = false;
  document.getElementById("peer").textContent = SG.clean(number);

  function metaNodes(m) {
    if (T.isJob(m)) {
      var s = T.statusInfo(m);
      return [SG.el("span", { class: "job-status " + s.state }, SG.icon(s.icon), " ", SG.el("span", { class: "job-label", text: SG.clean(s.label) })),
              " - " + SG.fmtTime(m.ts_ms, true)];
    }
    return [(m.direction === "out" ? "sent" : "from " + SG.clean(m.address)) + " - " + SG.fmtTime(m.ts_ms, true)];
  }

  function bubble(m) {
    var meta = SG.el("div", { class: "meta" });
    metaNodes(m).forEach(function (n) { meta.appendChild(typeof n === "string" ? document.createTextNode(n) : n); });
    return SG.el("li", { class: T.cssClass(m), "data-id": m.id },
      SG.el("div", { class: "body", text: SG.clean(m.body) }), meta);
  }

  function updateEmpty() { document.getElementById("thread-empty").hidden = entries.length > 0; }

  // Bring the list in line with `list` (already sorted): update changed bubbles, add new ones, drop vanished ones, fix order.
  function render(list) {
    var atBottom = (window.innerHeight + window.scrollY) >= document.body.offsetHeight - 80, next = {};
    list.forEach(function (m) {
      var old = shown[m.id], sig = T.signature(m);
      if (!old) { old = { li: bubble(m), sig: sig }; }
      else if (old.sig !== sig) { var li = bubble(m); thread.replaceChild(li, old.li); old = { li: li, sig: sig }; }
      next[m.id] = old;
    });
    Object.keys(shown).forEach(function (id) { if (!next[id] && shown[id].li.parentNode) { shown[id].li.parentNode.removeChild(shown[id].li); } });
    shown = next;
    list.forEach(function (m, i) {
      var li = shown[m.id].li;
      if (thread.children[i] !== li) { thread.insertBefore(li, thread.children[i] || null); }
    });
    entries = list;
    updateEmpty();
    if (atBottom) { window.scrollTo(0, document.body.scrollHeight); }
  }

  function fetchAll(cursor, acc, guard) {
    var q = "?conversation=" + encodeURIComponent(number) + "&limit=200" + (cursor ? "&after=" + cursor : "");
    return SG.api("GET", "/api/v1/messages" + q).then(function (res) {
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not load messages: " + SG.errorText(res)); } return null; }
      acc = acc.concat(res.data.messages);
      if (res.data.next_cursor && guard < 10) { return fetchAll(res.data.next_cursor, acc, guard + 1); }
      return acc;
    });
  }

  // One load at a time; a request that arrives meanwhile runs once more afterwards.
  function load() {
    if (loading) { again = true; return loading; }
    loading = fetchAll(null, [], 0).then(function (list) { if (list) { render(T.sorted(list)); } }).then(function () {
      loading = null;
      if (again) { again = false; load(); }
    }, function () { loading = null; });
    return loading;
  }

  window.SGCompose.mount({ number: number, onJob: function () { load(); } });
  load();
  // Live updates (Task 48): message.new (phone upload) and job.updated (queued/leased/sent/delivered/failed) re-read the thread
  // through the API. Without EventSource SG.live.on is a no-op, so jobs in flight are polled every 4 s, everything else on the
  // slow safety poll.
  var refresh = SG.live.debounce(load, 300);
  ["message.new", "job.updated", "resync"].forEach(function (t) { SG.live.on(t, refresh); });
  SG.poll(load, SG.live.SAFETY_POLL_MS);
  SG.poll(function () { if (T.hasActive(entries)) { load(); } }, 4000);
})();
