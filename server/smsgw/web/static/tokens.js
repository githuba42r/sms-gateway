(function () {
  "use strict";
  var SG = window.SG, RL = window.SGRowLabels, devNames = {};

  function load() {
    return SG.api("GET", "/api/v1/tokens").then(function (res) {
      var body = SG.clear(document.querySelector("#tokens tbody"));
      // A revoked token is gone for good: the page lists live tokens only (the API still reports revoked ones).
      ((res.data && res.data.tokens) || []).filter(function (t) { return !t.revoked; }).forEach(function (t) {
        body.appendChild(SG.el("tr", {},
          SG.el("td", { text: SG.clean(RL.tokenShownLabel(t)) }),
          SG.el("td", { text: t.scopes.join(", ") }),
          SG.el("td", { text: t.device_id ? SG.clean(devNames[t.device_id] || t.device_id) : "any" }),
          SG.el("td", { text: SG.fmtTime(t.created_ts, false) }),
          SG.el("td", { class: "actions-col" }, SG.el("div", { class: "row-actions" }, SG.iconButton({ icon: "ban", label: RL.tokenRevokeLabel(t, SG.fmtTime, devNames, SG.clean), kind: "danger",
            onclick: function () {
              if (window.confirm("Revoke this token? Clients using it stop working immediately.")) {
                SG.api("DELETE", "/api/v1/tokens/" + t.id).then(function (r) { if (!r.ok) { SG.flash(SG.errorText(r)); } return load(); });
              }
            } })))));
      });
    });
  }

  SG.api("GET", "/api/v1/devices").then(function (res) {
    var sel = document.getElementById("device");
    ((res.data && res.data.devices) || []).forEach(function (d) {
      devNames[d.id] = d.name;
      sel.appendChild(SG.el("option", { value: d.id, text: SG.clean(d.name) }));
    });
    return load();
  });

  document.getElementById("token-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target, scopes = [];
    f.querySelectorAll("input[name=scope]:checked").forEach(function (i) { scopes.push(i.value); });
    var body = { label: f.label.value.trim(), scopes: scopes };
    if (f.device.value) { body.device_id = f.device.value; }
    SG.api("POST", "/api/v1/tokens", body).then(function (res) {
      if (!res.ok) { return SG.flash("Create failed: " + SG.errorText(res)); }
      SG.flash("Token created.", "ok");
      document.getElementById("secret").textContent = res.data.token;
      document.getElementById("secret-box").hidden = false;
      load();
    });
  });
  document.getElementById("copy-secret").addEventListener("click", function (e) {
    SG.copyText(document.getElementById("secret").textContent, e.currentTarget);
  });
})();
