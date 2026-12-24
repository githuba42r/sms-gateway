(function () {
  "use strict";
  var SG = window.SG, EVENTS = ["message.received", "message.sent", "message.delivered", "message.failed", "device.offline"];
  var hooksBox = document.getElementById("hooks"), current = null;

  var evBox = document.getElementById("events");
  EVENTS.forEach(function (e) {
    evBox.appendChild(SG.el("label", { class: "inline" },
      SG.el("input", { type: "checkbox", name: "event", value: e, checked: e !== "device.offline" }), " " + e));
  });

  var form = document.getElementById("hook-form"), editing = null;

  SG.api("GET", "/api/v1/devices").then(function (res) {
    var sel = document.getElementById("hook-device");
    ((res.data && res.data.devices) || []).forEach(function (d) {
      sel.appendChild(SG.el("option", { value: d.id, text: SG.clean(d.name) }));
    });
  });

  function setEditing(w) {
    editing = w;
    document.getElementById("hook-title").textContent = w ? "Edit webhook" : "Add a webhook";
    SG.setIcon(document.getElementById("hook-submit"), w ? "save" : "plus", w ? "Save webhook changes" : "Create webhook");
    document.getElementById("hook-cancel").hidden = !w;
    if (!w) { form.reset(); return; }
    form.url.value = w.url;
    form.template.value = w.template || "";
    form.device.value = w.device_id || "";
    form.sim_number.value = w.sim_number || "";
    form.querySelectorAll("input[name=event]").forEach(function (i) { i.checked = w.events.indexOf(i.value) >= 0; });
    form.scrollIntoView();
  }
  document.getElementById("hook-cancel").addEventListener("click", function () { setEditing(null); });

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, events = [];
    f.querySelectorAll("input[name=event]:checked").forEach(function (i) { events.push(i.value); });
    var body = { url: f.url.value.trim(), events: events,
                 template: f.template.value.trim() ? f.template.value : null,
                 device_id: f.device.value || null, sim_number: f.sim_number.value.trim() || null };
    var req = editing ? SG.api("PATCH", "/api/v1/webhooks/" + editing.id, body)
                      : SG.api("POST", "/api/v1/webhooks", body);
    req.then(function (res) {
      if (!res.ok) { return SG.flash((editing ? "Save" : "Create") + " failed: " + SG.errorText(res)); }
      SG.flash(editing ? "Webhook updated." : "Webhook created.", "ok");
      if (!editing) {
        document.getElementById("secret").textContent = res.data.secret;
        document.getElementById("secret-box").hidden = false;
      }
      setEditing(null);
      load();
    });
  });
  document.getElementById("copy-secret").addEventListener("click", function (e) {
    SG.copyText(document.getElementById("secret").textContent, e.currentTarget);
  });

  function btn(icon, label, kind, fn) { return SG.iconButton({ icon: icon, label: label, kind: kind || "default", onclick: fn }); }

  function row(w) {
    return SG.el("div", { class: "hook" },
      SG.el("div", {}, SG.el("strong", { text: SG.clean(w.url) }), " ",
            SG.el("span", { class: "badge " + (w.enabled ? "online" : "stale"), text: w.enabled ? "enabled" : "disabled" })),
      SG.el("div", { class: "muted", text: w.events.join(", ") }),
      SG.el("div", { class: "actions" },
        btn("zap", "Send a test event to " + SG.clean(w.url), "default", function () {
          SG.api("POST", "/api/v1/webhooks/" + w.id + "/test", {}).then(function (r) {
            if (r.ok) { SG.flash("Test event queued.", "ok"); showLog(w); } else { SG.flash(SG.errorText(r)); }
          });
        }),
        btn("list", "Show deliveries for " + SG.clean(w.url), "default", function () { showLog(w); }),
        btn("edit", "Edit the webhook " + SG.clean(w.url), "default", function () { setEditing(w); }),
        btn(w.enabled ? "pause" : "play", (w.enabled ? "Disable the webhook " : "Enable the webhook ") + SG.clean(w.url), "default", function () {
          SG.api("PATCH", "/api/v1/webhooks/" + w.id, { enabled: !w.enabled }).then(function (r) {
            if (!r.ok) { SG.flash(SG.errorText(r)); }
            load();
          });
        }),
        btn("trash", "Delete the webhook " + SG.clean(w.url), "danger", function () {
          if (window.confirm("Delete this webhook?")) { SG.api("DELETE", "/api/v1/webhooks/" + w.id).then(function (r) { if (!r.ok) { SG.flash(SG.errorText(r)); } if (current && current.id === w.id) { current = null; document.getElementById("log-card").hidden = true; } load(); }); }
        })));
  }

  function load() {
    return SG.api("GET", "/api/v1/webhooks").then(function (res) {
      var hooks = (res.data && res.data.webhooks) || [];
      SG.clear(hooksBox);
      document.getElementById("hooks-empty").hidden = hooks.length > 0;
      hooks.forEach(function (w) { hooksBox.appendChild(row(w)); });
    });
  }

  function showLog(w) {
    current = w;
    document.getElementById("log-card").hidden = false;
    document.getElementById("log-url").textContent = SG.clean(w.url);
    refreshLog();
  }

  function refreshLog() {
    if (!current) { return; }
    SG.api("GET", "/api/v1/webhooks/" + current.id + "/deliveries?limit=50").then(function (res) {
      var body = SG.clear(document.querySelector("#log tbody"));
      ((res.data && res.data.deliveries) || []).forEach(function (d) {
        body.appendChild(SG.el("tr", {},
          SG.el("td", { text: SG.fmtTime(d.created_ts, false) }), SG.el("td", { text: SG.clean(d.event) }),
          SG.el("td", {}, SG.el("span", { class: "badge " + d.status, text: d.status })),
          SG.el("td", { text: String(d.attempt) }),
          SG.el("td", { text: (d.response_status ? d.response_status + " " : "") + SG.clean(d.response_prefix || "") })));
      });
    });
  }

  load();
  SG.poll(refreshLog, 5000);
})();
