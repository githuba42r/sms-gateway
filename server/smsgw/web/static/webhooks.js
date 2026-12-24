(function () {
  "use strict";
  var SG = window.SG, EVENTS = ["message.received", "message.sent", "message.delivered", "message.failed", "device.offline"];
  var hooksBox = document.getElementById("hooks"), current = null;

  var evBox = document.getElementById("events");
  EVENTS.forEach(function (e) {
    evBox.appendChild(SG.el("label", { class: "inline" },
      SG.el("input", { type: "checkbox", name: "event", value: e, checked: e !== "device.offline" }), " " + e));
  });

  document.getElementById("hook-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, events = [];
    f.querySelectorAll("input[name=event]:checked").forEach(function (i) { events.push(i.value); });
    var body = { url: f.url.value.trim(), events: events };
    if (f.template.value.trim()) { body.template = f.template.value; }
    SG.api("POST", "/api/v1/webhooks", body).then(function (res) {
      if (!res.ok) { return SG.flash("Create failed: " + SG.errorText(res)); }
      SG.flash("Webhook created.", "ok");
      document.getElementById("secret").textContent = res.data.secret;
      document.getElementById("secret-box").hidden = false;
      f.reset();
      load();
    });
  });
  document.getElementById("copy-secret").addEventListener("click", function (e) {
    SG.copyText(document.getElementById("secret").textContent, e.target);
  });

  function btn(label, fn, cls) { return SG.el("button", { type: "button", class: cls || "secondary small", text: label, onclick: fn }); }

  function row(w) {
    return SG.el("div", { class: "hook" },
      SG.el("div", {}, SG.el("strong", { text: SG.clean(w.url) }), " ",
            SG.el("span", { class: "badge " + (w.enabled ? "online" : "stale"), text: w.enabled ? "enabled" : "disabled" })),
      SG.el("div", { class: "muted", text: w.events.join(", ") }),
      SG.el("div", { class: "actions" },
        btn("Test", function () {
          SG.api("POST", "/api/v1/webhooks/" + w.id + "/test", {}).then(function (r) {
            if (r.ok) { SG.flash("Test event queued.", "ok"); showLog(w); } else { SG.flash(SG.errorText(r)); }
          });
        }),
        btn("Deliveries", function () { showLog(w); }),
        btn(w.enabled ? "Disable" : "Enable", function () {
          SG.api("PATCH", "/api/v1/webhooks/" + w.id, { enabled: !w.enabled }).then(load);
        }),
        btn("Delete", function () {
          if (window.confirm("Delete this webhook?")) { SG.api("DELETE", "/api/v1/webhooks/" + w.id).then(function () { if (current && current.id === w.id) { current = null; document.getElementById("log-card").hidden = true; } load(); }); }
        }, "danger small")));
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
