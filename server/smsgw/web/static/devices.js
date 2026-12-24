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

  function card(d) {
    var removeBtn;
    var simSel = SG.el("select", { "aria-label": "Default SIM" }, SG.el("option", { value: "", text: "Phone default" }));
    d.sims.forEach(function (s) {
      simSel.appendChild(SG.el("option", { value: String(s.subscription_id),
        text: SG.clean((s.label || "SIM " + s.subscription_id) + (s.number ? " (" + s.number + ")" : "")) }));
    });
    if (d.default_sim !== null && d.default_sim !== undefined) { simSel.value = String(d.default_sim); }
    var stat = SG.el("span", { class: "badge " + d.status, text: d.status });
    return SG.el("article", { class: "card" },
      SG.el("h2", {}, SG.clean(d.name) + " ", stat, d.is_default ? SG.el("span", { class: "badge default", text: "default" }) : null),
      SG.el("dl", {},
        SG.el("dt", { text: "Last heartbeat" }), SG.el("dd", { text: SG.fmtTime(d.last_heartbeat_ts, false) }),
        SG.el("dt", { text: "Battery" }), SG.el("dd", { text: d.battery === null || d.battery === undefined ? "unknown" : d.battery + "%" }),
        SG.el("dt", { text: "Network" }), SG.el("dd", { text: SG.clean(d.network || "unknown") }),
        SG.el("dt", { text: "App version" }), SG.el("dd", { text: SG.clean(d.app_version || "unknown") })),
      SG.el("div", { class: "row" }, simSel,
        act("save", "Save the default SIM for " + SG.clean(d.name), "default", function () {
          call("PATCH", "/api/v1/devices/" + d.id, { default_sim: simSel.value === "" ? null : parseInt(simSel.value, 10) }, "Default SIM saved.");
        })),
      SG.el("div", { class: "actions" },
        act("edit", "Rename " + SG.clean(d.name), "default", function () {
          var n = window.prompt("New device name", SG.clean(d.name));
          if (n && n.trim()) { call("PATCH", "/api/v1/devices/" + d.id, { name: n.trim() }, "Renamed."); }
        }),
        d.is_default ? null : act("star", "Make " + SG.clean(d.name) + " the default device", "default", function () {
          call("PUT", "/api/v1/account/default-device", { device_id: d.id }, "Default device set.");
        }),
        act("activity", "Probe " + SG.clean(d.name) + " (ask the phone to answer)", "default", function () { call("POST", "/api/v1/devices/" + d.id + "/probe", {}, "Probe sent; the phone should answer shortly."); }),
        act("refresh", "Resync " + SG.clean(d.name), "default", function () { call("POST", "/api/v1/devices/" + d.id + "/resync", {}, "Resync requested."); }),
        removeBtn = act("unlink", "Remove " + SG.clean(d.name), "danger", function () {
          remove.open({ device: d, restoreFocus: removeBtn, onDone: function () { load().then(loadContacts); } });
        })));
  }

  // ---- synced contacts (Task 41): last sync + Sync + Forget per device. Rendered once (and after an action), NOT by the 15 s poll, so an
  // open "Forget" confirmation is never wiped. Contacts themselves are not loaded here, only the per-device sync status.
  var C = window.SGContacts, P = window.SGContactsPanel, forget = P.mountForget("contacts-forget"), cbox = document.getElementById("contact-rows");
  var cdevs = [];
  function contactRow(d, synced) {
    var info = SG.el("span", { class: "contact-info" }, SG.el("strong", { text: SG.clean(d.name) }), " ",
      SG.el("span", { class: "muted", text: C.syncedLine(synced[d.id]) || "No contacts synced yet" }));
    var note = SG.el("span", { class: "muted small", role: "status" });
    var syncBtn = act("refresh", "Sync contacts from " + SG.clean(d.name), "default", function () {
      note.textContent = "";
      P.syncDevice({ device: d, button: syncBtn, note: function (t, k) { note.textContent = t; note.className = "small " + (k === "ok" ? "ok" : k === "error" ? "danger" : "muted"); },
                     onFinished: function () { loadContacts(); } });
    });
    var forgetBtn = act("trash", "Forget synced contacts from " + SG.clean(d.name), "danger", function () {
      forget.open({ scope: SG.clean(d.name), request: { method: "DELETE", path: "/api/v1/devices/" + d.id + "/contacts" }, restoreFocus: forgetBtn,
                    onDone: function () { loadContacts(); } });
    });
    return SG.el("li", {}, info, syncBtn, forgetBtn, note);
  }
  function loadContacts() {
    return P.fetchSynced().then(function (synced) {
      SG.clear(cbox);
      cdevs.forEach(function (d) { cbox.appendChild(contactRow(d, synced)); });
      document.getElementById("contacts-empty").hidden = cdevs.length > 0;
      var any = Object.keys(synced).some(function (k) { return synced[k].last_complete_ts; });
      document.getElementById("contacts-hint").hidden = any || !cdevs.length;
    });
  }

  var firstLoad = true;
  function load() {
    return SG.api("GET", "/api/v1/devices").then(function (res) {
      var devs = (res.data && res.data.devices) || [];
      SG.clear(box);
      document.getElementById("devices-empty").hidden = devs.length > 0;
      devs.forEach(function (d) { box.appendChild(card(d)); });
      cdevs = devs;
      if (firstLoad) { firstLoad = false; loadContacts(); }
    });
  }
  load();
  SG.poll(load, 15000);
})();
