(function () {
  "use strict";
  var SG = window.SG, list = document.getElementById("conversations");

  function load() {
    SG.api("GET", "/api/v1/conversations").then(function (res) {
      var convs = (res.data && res.data.conversations) || [];
      SG.clear(list);
      document.getElementById("conv-empty").hidden = convs.length > 0;
      convs.forEach(function (c) {
        var a = SG.el("a", { href: "/conversation/" + encodeURIComponent(c.address), text: SG.clean(c.address) });
        list.appendChild(SG.el("li", {}, a,
          SG.el("span", { class: "muted", text: " " + c.count + " messages, " + SG.fmtTime(c.last_ts_ms, true) })));
      });
    });
  }

  var field = window.SGRecipient.mount();
  window.SGCompose.mount({
    recipients: field,
    onDevices: field.setDevices,
    onJob: function (job, text) {
      var state = SG.el("span", { class: "badge pending", text: job.state });
      var li = SG.el("li", {}, SG.el("strong", { text: SG.clean(job.to_masked) + ": " }),
                     SG.el("span", { text: SG.clean(text.length > 60 ? text.slice(0, 60) + "..." : text) + " " }), state);
      document.getElementById("sent").prepend(li);
      window.SGCompose.track(job, function (s) { state.textContent = s; state.className = "badge " + s; load(); });
    }
  });
  // Task 48: live updates (message.new, job.updated: ids and states only) re-fetch the list through the API; slow safety poll.
  var reload = SG.live.debounce(load, 300);
  ["message.new", "job.updated", "resync"].forEach(function (t) { SG.live.on(t, reload); });
  SG.live.on("contacts.synced", function (d) { window.SGContactsPanel.nudge(d.device_id); });
  load();
  SG.poll(load, SG.live.SAFETY_POLL_MS);
})();
