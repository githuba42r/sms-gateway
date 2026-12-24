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
    if (d.status === "blocked") {
      row.appendChild(btn("check", "Unblock device " + SG.clean(d.name), "default", function () {
        call("POST", "/api/v1/admin/devices/" + d.id + "/unblock", {}, "Device unblocked (failed jobs stay failed)."); }));
    } else if (d.status !== "revoked" && d.status !== "unregistered") {
      row.appendChild(btn("ban", "Block device " + SG.clean(d.name), "danger", function () {
        if (!window.confirm("Block " + SG.clean(d.name) + "? It is rejected at once and its queued messages fail. Reversible.")) { return; }
        call("POST", "/api/v1/admin/devices/" + d.id + "/block", {}, "Device blocked."); }));
    }
    row.appendChild(btn("trash", "Remove device " + SG.clean(d.name), "danger", function () {
      var typed = window.prompt("Removing deletes the device and its messages and jobs. Type the device name (" + SG.clean(d.name) + ") to confirm:");
      if (typed === null) { return; }
      call("DELETE", "/api/v1/admin/devices/" + d.id, { confirm: typed }, "Device removed."); }));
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
      var acts = SG.clear(byId("u-actions"));
      if (u.status === "active") {
        acts.appendChild(btn("ban", "Block this user", "danger", function () {
          if (!window.confirm("Block this user? Sessions, API keys, devices and webhooks stop immediately. Reversible.")) { return; }
          call("POST", "/api/v1/admin/users/" + id + "/block", {}, "User blocked."); }));
      }
      if (u.status === "disabled") {
        acts.appendChild(btn("check", "Unblock this user", "default", function () { call("POST", "/api/v1/admin/users/" + id + "/unblock", {}, "User unblocked."); }));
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
  load();
})();
