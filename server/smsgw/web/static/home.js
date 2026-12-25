(function () {
  "use strict";
  var SG = window.SG;

  var field = window.SGRecipient.mount();
  // MMS (static/mms.js): the same attach / drop / paste / chips / size meter as the Conversations composer. Several recipients go in
  // ONE request (`to` is a list): the server shares the staged files between the jobs, the first job takes over the staged ids.
  window.SGCompose.mount(window.SGMms.composeOptions({
    recipients: field,
    onDevices: field.setDevices,
    onJob: function (job, text) {
      var state = SG.el("span", { class: "badge pending", text: job.state });
      var shown = text ? (text.length > 60 ? text.slice(0, 60) + "..." : text) : "Picture message";
      var li = SG.el("li", {}, SG.el("strong", { text: SG.clean(job.to_masked) + ": " }),
                     SG.el("span", { text: SG.clean(shown) + " " }), state);
      document.getElementById("sent").prepend(li);
      window.SGCompose.track(job, function (s) { state.textContent = s; state.className = "badge " + s; });
    }
  }));
  function who() {
    var n = field.chips.count();
    return n === 0 ? "the recipients you add" : n === 1 ? field.chips.values()[0] : n + " recipients";
  }
  window.SGMms.mount({ pane: "send-card", number: who });
  // Task 58: /?to=<number> (the Contacts page's "send message") pre-fills the recipient and goes on to the message box
  (function prefill() {
    var B = window.SGContactBook, to = B && B.toParam(window.location.search);
    if (to) { field.addTyped(to); var t = document.getElementById("text"); if (t) { t.focus(); } }
  })();
  // Task 48: the contacts panel follows a live contacts.synced event (the conversation list moved to /conversations, Task 54).
  SG.live.on("contacts.synced", function (d) { window.SGContactsPanel.nudge(d.device_id); });
})();
