(function () {
  "use strict";
  var SG = window.SG, box = document.getElementById("devices");

  function act(icon, label, kind, fn) { return SG.iconButton({ icon: icon, label: label, kind: kind || "default", onclick: fn }); }

  function call(method, path, body, okMsg) {
    return SG.api(method, path, body).then(function (res) {
      if (res.ok) { SG.flash(okMsg || "Done.", "ok"); } else { SG.flash(SG.errorText(res)); }
      return load();
    });
  }

  var remove = window.SGDeviceRemove.mountRemove("device-remove");

  var C = window.SGContacts, P = window.SGContactsPanel, D = window.SGDevices, forget = P.mountForget("contacts-forget");
  // Contacts sync state per device, kept across the 15 s re-render of the cards: {busy, note:{text, kind}} and the live sync button.
  var cstate = {}, syncBtns = {}, noteEls = {}, synced = {};

  function paintSync(id) {
    var st = cstate[id], b = syncBtns[id], n = noteEls[id];
    if (n) {
      var note = st && st.note;
      n.className = D.noteClass(note && note.kind);
      if (note && note.kind === "ok") {
        // Task 63: a green note goes by itself after 15 s (counted from when it appeared, so the 15 s card re-render does not restart
        // it) and has a close button; the fixed span stays for aria-live.
        var left = SG.toast.duration() - (Date.now() - note.at);
        if (left <= 0) { st.note = null; SG.toast.show(n, ""); }
        else if (n._note !== note) {
          n._note = note;
          SG.toast.show(n, note.text, { duration: left, onGone: function () { if (st.note === note) { st.note = null; } } });
        }
      } else { n._note = null; SG.toast.show(n, ""); n.textContent = note ? note.text : ""; }
    }
    if (b && st && st.busy && b.getAttribute("aria-busy") !== "true") { SG.setBusy(b, true, "Asking the phone to sync contacts"); }
  }
  function startSync(d) {
    var st = cstate[d.id] = { busy: false, note: null };
    paintSync(d.id);
    P.syncDevice({ device: d, button: null,
      onBusy: function (busy) {
        st.busy = busy;
        var b = syncBtns[d.id];
        if (b) { if (busy) { SG.setBusy(b, true, "Asking the phone to sync contacts"); } else { SG.setBusy(b, false); } }
      },
      note: function (text, kind) { st.note = { text: text, kind: kind, at: Date.now() }; paintSync(d.id); },
      onFinished: function () { load(); } });
  }

  // Task 74b: one line per alert, dismissed for good with the x (server-side; deleting the device clears it too)
  function alertBanner(d, a, name) {
    return SG.el("div", { class: "banner device-alert", role: "status", "data-alert": a.kind },
      SG.el("span", { text: D.alertText(a.kind) }),
      act("x", "Dismiss this alert for " + name, "subtle", function () {
        var q = D.dismissRequest(d.id, a.kind);
        SG.api(q.method, q.path).then(function (res) { if (!res.ok) { SG.flash(SG.errorText(res)); } return load(); });
      }));
  }

  function card(d) {
    var removeBtn, forgetBtn, syncBtn, name = SG.clean(d.name);
    var simSel = SG.el("select", { "aria-label": "Default SIM" }, SG.el("option", { value: "", text: "Phone default" }));
    d.sims.forEach(function (s) {
      simSel.appendChild(SG.el("option", { value: String(s.subscription_id),
        text: SG.clean((s.label || "SIM " + s.subscription_id) + (s.number ? " (" + s.number + ")" : "")) }));
    });
    if (d.default_sim !== null && d.default_sim !== undefined) { simSel.value = String(d.default_sim); }
    var stat = SG.el("span", { class: "badge " + d.status, text: d.status });
    var line = D.contactsLine(C.syncedLine(synced[d.id]));
    var note = SG.el("span", { class: "small", role: "status" });
    noteEls[d.id] = note;
    var shown = D.alertsOf(d), alerts = shown.length ? SG.el("div", { class: "device-alerts" }) : null;
    shown.forEach(function (a) { alerts.appendChild(alertBanner(d, a, name)); });
    var el = SG.el("article", { class: "card" },
      SG.el("h2", {}, name + " ", stat, d.is_default ? SG.el("span", { class: "badge default", text: "default" }) : null),
      alerts,
      SG.el("dl", {},
        SG.el("dt", { text: "Last heartbeat" }), SG.el("dd", { text: SG.fmtTime(d.last_heartbeat_ts, false) }),
        SG.el("dt", { text: "Battery" }), SG.el("dd", { text: d.battery === null || d.battery === undefined ? "unknown" : d.battery + "%" }),
        SG.el("dt", { text: "Network" }), SG.el("dd", { text: SG.clean(d.network || "unknown") }),
        SG.el("dt", { text: "App version" }), SG.el("dd", { text: SG.clean(d.app_version || "unknown") }),
        SG.el("dt", { text: "Contacts" }), SG.el("dd", { class: "muted contacts-line", text: line })),
      SG.el("div", { class: "row" }, simSel,
        act("save", "Save the default SIM for " + name, "default", function () {
          call("PATCH", "/api/v1/devices/" + d.id, { default_sim: simSel.value === "" ? null : parseInt(simSel.value, 10) }, "Default SIM saved.");
        })),
      SG.el("div", { class: "actions" },
        act("edit", "Rename " + name, "default", function () {
          var n = window.prompt("New device name", name);
          if (n && n.trim()) { call("PATCH", "/api/v1/devices/" + d.id, { name: n.trim() }, "Renamed."); }
        }),
        d.is_default ? null : act("star", "Make " + name + " the default device", "default", function () {
          call("PUT", "/api/v1/account/default-device", { device_id: d.id }, "Default device set.");
        }),
        act("activity", "Probe " + name + " (ask the phone to answer)", "default", function () { call("POST", "/api/v1/devices/" + d.id + "/probe", {}, "Probe sent; the phone should answer shortly."); }),
        act("refresh", "Resync " + name, "default", function () { call("POST", "/api/v1/devices/" + d.id + "/resync", {},
          "Resync requested: the phone uploads its texts in the background (the first time, all of them) and they appear in Conversations. The phone needs Read existing messages allowed (app, Setup checklist); its Messages and history page shows the result."); }),
        syncBtn = act("users", D.syncLabel(name), "default", function () { if (!(cstate[d.id] && cstate[d.id].busy)) { startSync(d); } }),
        forgetBtn = act("trash", D.forgetLabel(name), "danger", function () {
          forget.open({ scope: name, request: { method: "DELETE", path: "/api/v1/devices/" + d.id + "/contacts" }, restoreFocus: forgetBtn,
                        onDone: function () { load(); } });
        }),
        removeBtn = act("unlink", "Remove " + name, "danger", function () {
          remove.open({ device: d, restoreFocus: removeBtn, onDone: function () { load(); } });
        })),
      note);
    var entry = synced[d.id];
    if (entry && entry.last_complete_ts) { syncBtn.title = D.syncLabel(name) + ". " + line; syncBtn.setAttribute("data-tip", syncBtn.title); }
    syncBtns[d.id] = syncBtn;
    paintSync(d.id);
    return el;
  }

  var lastLoad = null;
  function load() {
    lastLoad = Date.now();
    return Promise.all([SG.api("GET", "/api/v1/devices"), P.fetchSynced()]).then(function (r) {
      var res = r[0], devs = (res.data && res.data.devices) || [];
      synced = r[1];
      SG.clear(box);
      syncBtns = {}; noteEls = {};
      document.getElementById("devices-empty").hidden = devs.length > 0;
      devs.forEach(function (d) { box.appendChild(card(d)); });
      var any = Object.keys(synced).some(function (k) { return synced[k].last_complete_ts; });
      document.getElementById("contacts-hint").hidden = any || !devs.length;
    });
  }
  // Task 48: live updates replace the 15 s polling. device.* and contacts.synced re-load the cards (debounced: a heartbeat burst is
  // one reload); a safety poll covers a dropped stream, a proxy that cuts or buffers it, or a multi-process server. Task 50: it
  // runs every 60 s while the stream is healthy and every 15 s while it is down (SG.live.pollDue, checked every 5 s).
  var reload = SG.live.debounce(function () { if (!busyEditing()) { load(); } else { pendingReload = true; } }, 250);
  var pendingReload = false;
  function busyEditing() {
    var a = document.activeElement;            // never rebuild the cards under an open SIM menu
    return !!(a && a.tagName === "SELECT" && box.contains(a));
  }
  box.addEventListener("focusout", function () { if (pendingReload) { pendingReload = false; reload(); } });
  ["device.paired", "device.updated", "device.removed", "contacts.synced", "resync"].forEach(function (t) { SG.live.on(t, reload); });
  SG.live.on("contacts.synced", function (d) { P.nudge(d.device_id); });

  var openLink = document.getElementById("pair-open");
  var pair = window.SGPairPanel.mount("devpair", {
    onPaired: function () { load(); },
    onClose: function () { if (openLink) { openLink.focus(); } }
  });
  if (openLink && pair) {
    openLink.addEventListener("click", function (ev) {
      ev.preventDefault();
      pair.open();
      document.getElementById("devpair-title").setAttribute("tabindex", "-1");
      document.getElementById("devpair-title").focus();
    });
  }

  load();
  SG.poll(function () { if (SG.live.pollDue(lastLoad)) { load(); } }, 5000);
})();
