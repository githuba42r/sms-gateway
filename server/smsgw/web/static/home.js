(function () {
  "use strict";
  var SG = window.SG;

  var field = window.SGRecipient.mount();
  window.SGCompose.mount({
    recipients: field,
    onDevices: field.setDevices,
    onJob: function (job, text) {
      var state = SG.el("span", { class: "badge pending", text: job.state });
      var li = SG.el("li", {}, SG.el("strong", { text: SG.clean(job.to_masked) + ": " }),
                     SG.el("span", { text: SG.clean(text.length > 60 ? text.slice(0, 60) + "..." : text) + " " }), state);
      document.getElementById("sent").prepend(li);
      window.SGCompose.track(job, function (s) { state.textContent = s; state.className = "badge " + s; });
    }
  });
  // Task 48: the contacts panel follows a live contacts.synced event (the conversation list moved to /conversations, Task 54).
  SG.live.on("contacts.synced", function (d) { window.SGContactsPanel.nudge(d.device_id); });
})();
