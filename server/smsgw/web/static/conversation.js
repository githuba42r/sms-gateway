(function () {
  "use strict";
  var SG = window.SG, number = document.body.dataset.number;
  var thread = document.getElementById("thread"), seen = {}, cursor = null, pending = [];
  document.getElementById("peer").textContent = SG.clean(number);

  function makeCursor(m) {   // mirrors smsgw.messages.encode_cursor: urlsafe base64 of "<ts_ms>:<id>"
    return btoa(m.ts_ms + ":" + m.id).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function bubble(m) {
    var out = m.direction === "out";
    return SG.el("li", { class: "msg " + (out ? "out" : "in"), "data-id": m.id },
      SG.el("div", { class: "body", text: SG.clean(m.body) }),
      SG.el("div", { class: "meta", text: (out ? "sent" : "from " + SG.clean(m.address)) + " - " + SG.fmtTime(m.ts_ms, true) }));
  }

  function updateEmpty() { document.getElementById("thread-empty").hidden = thread.children.length > 0; }

  function fetchPage(guard) {
    var q = "?conversation=" + encodeURIComponent(number) + "&limit=200" + (cursor ? "&after=" + cursor : "");
    return SG.api("GET", "/api/v1/messages" + q).then(function (res) {
      if (!res.ok) { return res.status === 0 ? null : SG.flash("Could not load messages: " + SG.errorText(res)); }
      var atBottom = (window.innerHeight + window.scrollY) >= document.body.offsetHeight - 80;
      var fresh = [];
      res.data.messages.forEach(function (m) {
        cursor = makeCursor(m);
        if (!seen[m.id]) { seen[m.id] = true; fresh.push(m); }
      });
      // a synced "out" message replaces its pending bubble (matched by body + time, see threadmerge.js)
      var r = window.SGThreadMerge.reconcile(pending, fresh);
      pending = r.pending;
      r.matched.forEach(drop);
      fresh.forEach(function (m) { thread.appendChild(bubble(m)); });
      updateEmpty();
      if (atBottom) { window.scrollTo(0, document.body.scrollHeight); }
      if (res.data.next_cursor && guard < 10) { return fetchPage(guard + 1); }
    });
  }

  function drop(entry) {
    if (entry.li.parentNode) { entry.li.parentNode.removeChild(entry.li); }
    if (entry.stop) { entry.stop(); }
    updateEmpty();
  }

  window.SGCompose.mount({
    number: number,
    onJob: function (job, text) {
      var state = SG.el("span", { class: "badge pending", text: job.state });
      var note = SG.el("span", {});
      var li = SG.el("li", { class: "msg out pending" }, SG.el("div", { class: "body", text: SG.clean(text) }),
                     SG.el("div", { class: "meta" }, "sending: ", state, note));
      var entry = { text: text, createdMs: Date.now(), li: li, failed: false, stop: null };
      thread.appendChild(li);
      pending.push(entry);
      updateEmpty();
      entry.stop = window.SGCompose.track(job, function (s, data) {
        state.textContent = s; state.className = "badge " + s;
        if (s === "failed" || s === "expired" || s === "unknown") {
          entry.failed = true;       // never matched against a synced message; stays until dismissed
          li.className = "msg out failed";
          note.textContent = " - NOT SENT" + (data && data.failure_reason ? ": " + SG.clean(data.failure_reason) : "") + " ";
          note.appendChild(SG.iconButton({ icon: "x", label: "Dismiss the failed message notice", kind: "subtle", onclick: function () {
            pending = pending.filter(function (p) { return p !== entry; });
            drop(entry);
          } }));
        } else if (s === "delivered") { li.className = "msg out"; }
        fetchPage(0);
      });
    }
  });
  fetchPage(0);
  // Task 48: a live message.new (ids only) re-fetches the newest page through the API; slow safety poll for a dropped stream.
  var refresh = SG.live.debounce(function () { fetchPage(0); }, 300);
  ["message.new", "resync"].forEach(function (t) { SG.live.on(t, refresh); });
  SG.poll(function () { fetchPage(0); }, SG.live.SAFETY_POLL_MS);
})();
