(function () {
  "use strict";
  var SG = window.SG, number = document.body.dataset.number;
  var thread = document.getElementById("thread"), seen = {}, cursor = null;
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

  function fetchPage(guard) {
    var q = "?conversation=" + encodeURIComponent(number) + "&limit=200" + (cursor ? "&after=" + cursor : "");
    return SG.api("GET", "/api/v1/messages" + q).then(function (res) {
      if (!res.ok) { return SG.flash("Could not load messages: " + SG.errorText(res)); }
      var atBottom = (window.innerHeight + window.scrollY) >= document.body.offsetHeight - 80;
      res.data.messages.forEach(function (m) {
        cursor = makeCursor(m);
        if (!seen[m.id]) { seen[m.id] = true; thread.appendChild(bubble(m)); }
      });
      document.getElementById("thread-empty").hidden = thread.children.length > 0;
      if (atBottom) { window.scrollTo(0, document.body.scrollHeight); }
      if (res.data.next_cursor && guard < 10) { return fetchPage(guard + 1); }
    });
  }

  window.SGCompose.mount({
    number: number,
    onJob: function (job, text) {
      var state = SG.el("span", { class: "badge pending", text: job.state });
      var li = SG.el("li", { class: "msg out pending" }, SG.el("div", { class: "body", text: SG.clean(text) }),
                     SG.el("div", { class: "meta" }, "sending: ", state));
      thread.appendChild(li);
      document.getElementById("thread-empty").hidden = true;
      window.SGCompose.track(job, function (s) {
        state.textContent = s; state.className = "badge " + s; fetchPage(0);
      });
    }
  });
  fetchPage(0);
  SG.poll(function () { fetchPage(0); }, 5000);
})();
