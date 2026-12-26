(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var id = document.body.dataset.accountId;

  function btn(icon, label, kind, fn) { return SG.iconButton({ icon: icon, label: label, kind: kind || "default", onclick: fn }); }
  function call(verb, path, body, msg, then) {
    SG.api(verb, path, body).then(function (r) {
      SG.flash(r.ok ? msg : SG.errorText(r), r.ok ? "ok" : "error");
      if (r.ok && then) { then(); } else { load(); }
    });
  }

  function fact(dl, k, v) { dl.appendChild(SG.el("dt", { text: k })); dl.appendChild(SG.el("dd", { text: v })); }

  function deviceActions(d) {
    var cell = SG.el("td", { class: "actions-col" }), row = SG.el("div", { class: "row-actions" });
    cell.appendChild(row);
    window.SGAdminLogic.deviceActionSpecs(d, SG.clean).forEach(function (s) {
      row.appendChild(btn(s.icon, s.label, s.kind, function () {
        if (s.confirm && !window.confirm(s.confirm)) { return; }
        var body = {};
        if (s.id === "remove") {
          var typed = window.prompt(s.prompt);
          if (typed === null) { return; }
          body = { confirm: typed };
        }
        call(s.verb, s.path, body, s.msg);
      }));
    });
    return cell;
  }

  function load() {
    SG.api("GET", "/api/v1/admin/users/" + id).then(function (res) {
      if (!res.ok) { SG.flash(res.status === 404 ? "This user no longer exists." : SG.errorText(res)); return; }
      var u = res.data.user;
      byId("u-name").textContent = SG.clean(u.type === "cloud" && u.email ? u.email : u.username);
      var dl = SG.clear(byId("u-facts"));
      fact(dl, "Type", u.type === "cloud" ? "Cloud (Google sign-in)" : "Local (username and password)");
      fact(dl, "Username", SG.clean(u.username)); fact(dl, "Email", SG.clean(u.email || "-"));
      fact(dl, "Role", u.role); fact(dl, "Status", u.status === "disabled" ? "blocked" : u.status);
      fact(dl, "Two-factor", u.type === "cloud" ? "handled by Google" : (u.totp_enabled ? "on" : "off"));
      fact(dl, "Created", SG.fmtTime(u.created_ts, false)); fact(dl, "Last seen", u.last_seen_ts ? SG.fmtTime(u.last_seen_ts, false) : "never");
      // linked Google accounts: each one's email, how it was linked, when, and its last sign-in
      var links = res.data.google_accounts || [];
      fact(dl, "Google linked", links.length ? (links.length === 1 ? "yes" : "yes, " + links.length + " accounts") : "no");
      links.forEach(function (l) {
        fact(dl, "Google account", SG.clean(l.email || "(no email recorded)") + " (" + l.via + "), linked " + SG.fmtTime(l.linked_ts, false) +
             ", last sign-in " + (l.last_used_ts ? SG.fmtTime(l.last_used_ts, false) : "never"));
      });
      var acts = SG.clear(byId("u-actions"));
      if (u.status === "active") {
        acts.appendChild(btn("ban", "Block this user", "danger", function () {
          if (!window.confirm("Block this user? Sessions, API keys, devices and webhooks stop immediately. Reversible.")) { return; }
          call("POST", "/api/v1/admin/users/" + id + "/block", {}, "User blocked."); }));
      }
      if (u.status === "disabled") {
        acts.appendChild(btn("unlock", "Unblock this user", "default", function () { call("POST", "/api/v1/admin/users/" + id + "/unblock", {}, "User unblocked."); }));
      }
      acts.appendChild(btn("trash", "Delete this user", "danger", function () {
        var typed = window.prompt("Deleting removes the account with its devices, messages, webhooks and API keys. This cannot be undone.\n\nType the username or email to confirm:");
        if (typed === null) { return; }
        call("DELETE", "/api/v1/admin/users/" + id, { confirm: typed }, "User deleted.", function () { window.location.href = "/admin/users"; }); }));
      var body = SG.clear(document.querySelector("#devices tbody"));
      byId("devices-empty").hidden = res.data.devices.length > 0;
      res.data.devices.forEach(function (d) {
        body.appendChild(SG.el("tr", {}, SG.el("td", { text: SG.clean(d.name) }), SG.el("td", { text: d.status }),
          SG.el("td", { text: SG.fmtTime(d.last_heartbeat_ts, false) }), SG.el("td", { text: SG.clean(d.app_version || "-") }),
          SG.el("td", { text: d.battery === null ? "-" : d.battery + "%" }), SG.el("td", { text: String(d.sim_count) }),
          deviceActions(d)));
      });
    });
  }
  var own = byId("acct-open-here");          // your own record: the same "Your account" dialog the header opens
  if (own) { own.addEventListener("click", function () { var o = byId("account-open"); if (o) { o.click(); } }); }
  load();
})();
