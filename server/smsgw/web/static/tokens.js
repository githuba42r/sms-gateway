(function () {
  "use strict";
  var SG = window.SG, RL = window.SGRowLabels, TT = window.SGTokenTabs, devNames = {};

  function revokeButton(t) {
    return SG.iconButton({ icon: "ban", label: RL.tokenRevokeLabel(t, SG.fmtTime, devNames, SG.clean), kind: "danger",
      onclick: function () {
        if (window.confirm("Revoke this token? Clients using it stop working immediately.")) {
          SG.api("DELETE", "/api/v1/tokens/" + t.id).then(function (r) { if (!r.ok) { SG.flash(SG.errorText(r)); } return load(); });
        }
      } });
  }

  function load() {
    return SG.api("GET", "/api/v1/tokens").then(function (res) {
      var all = (res.data && res.data.tokens) || [];
      // A revoked token is gone for good: the page lists live tokens only (the API still reports revoked ones).
      var body = SG.clear(document.querySelector("#tokens tbody"));
      TT.rows(all, "api").forEach(function (t) {
        body.appendChild(SG.el("tr", {},
          SG.el("td", { text: SG.clean(RL.tokenShownLabel(t)) }),
          SG.el("td", { text: t.scopes.join(", ") }),
          SG.el("td", { text: t.device_id ? SG.clean(devNames[t.device_id] || t.device_id) : "any" }),
          SG.el("td", { text: SG.fmtTime(t.created_ts, false) }),
          SG.el("td", { class: "actions-col" }, SG.el("div", { class: "row-actions" }, revokeButton(t)))));
      });
      var ext = SG.clear(document.querySelector("#ext-tokens tbody"));
      var rows = TT.rows(all, "extension");
      document.getElementById("ext-empty").hidden = rows.length > 0;
      rows.forEach(function (t) {
        var b = TT.badge(t);
        ext.appendChild(SG.el("tr", {},
          SG.el("td", { text: SG.clean(RL.tokenShownLabel(t)) }),
          SG.el("td", {}, b ? SG.el("span", { class: "badge default", text: b.text }) : null,
                b && b.detail ? SG.el("span", { class: "muted", text: " " + b.detail }) : null),
          SG.el("td", { text: SG.fmtTime(t.created_ts, false) }),
          SG.el("td", { class: "actions-col" }, SG.el("div", { class: "row-actions" }, revokeButton(t)))));
      });
    });
  }

  // Tabs (ARIA tablist, roving tabindex, arrow keys). Without this script both panels stay visible, each with its heading.
  (function tabs() {
    var wrap = document.getElementById("token-tabs");
    var panels = {}, buttons = {};
    TT.TABS.forEach(function (t) { panels[t.id] = document.getElementById(TT.panelId(t.id)); });
    if (!wrap || TT.TABS.some(function (t) { return !panels[t.id]; })) { return; }
    var storage = null;
    try { storage = window.localStorage; } catch (e) { storage = null; }
    function choose(id, focus) {
      TT.viewModel(id).forEach(function (v) {
        buttons[v.id].setAttribute("aria-selected", v.selected ? "true" : "false");
        buttons[v.id].tabIndex = v.tabindex;
        panels[v.id].hidden = v.panelHidden;
      });
      TT.save(storage, id);
      if (focus) { buttons[id].focus(); }
    }
    TT.TABS.forEach(function (t) {
      var b = SG.tabButton({ id: TT.tabId(t.id), role: "tab", "aria-controls": TT.panelId(t.id), "class": "tab" }, t.label);
      b.addEventListener("click", function () { choose(t.id, false); });
      b.addEventListener("keydown", function (ev) {
        var next = TT.nextTab(t.id, ev.key);
        if (next) { ev.preventDefault(); choose(next, true); }
      });
      wrap.appendChild(b);
      buttons[t.id] = b;
      panels[t.id].setAttribute("role", "tabpanel");
      panels[t.id].setAttribute("aria-labelledby", b.id);
    });
    wrap.hidden = false;
    choose(TT.load(storage), false);
  })();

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
