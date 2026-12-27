(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var page = 1, pageSize = 50, total = 0, me = null;

  function showLink(link) {
    byId("secret").textContent = link;
    byId("secret-box").hidden = false;
    byId("copy-secret").onclick = function (ev) { SG.copyText(link, ev.currentTarget); };
  }

  function done(res, okMsg) {
    if (!res.ok) { SG.flash(SG.errorText(res)); return false; }
    SG.flash(okMsg, "ok");
    if (res.data && res.data.invite_link) { showLink(res.data.invite_link); }
    return true;
  }

  function act(icon, label, kind, fn) {
    return SG.iconButton({ icon: icon, label: label, kind: kind || "default", onclick: fn });
  }

  // The buttons come from window.SGAdminLogic.actionSpecs (DOM-free, node-tested): every name uses the label the row shows.
  function actions(u) {
    var cell = SG.el("td", { class: "actions-col" }), row = SG.el("div", { class: "row-actions" });
    window.SGAdminLogic.actionSpecs(u, me, SG.clean).forEach(function (s) {
      if (s.href) { row.appendChild(SG.iconButton({ href: s.href, icon: s.icon, label: s.label })); return; }
      row.appendChild(act(s.icon, s.label, s.kind, function () {
        if (s.confirm && !window.confirm(s.confirm)) { return; }
        SG.api(s.verb, s.path, {}).then(function (r) { done(r, s.msg); refresh(); });
      }));
    });
    cell.appendChild(row);
    return cell;
  }

  // Type / role / status / 2FA are chips, centred in their cells (Task 33).
  function chip(text, kind) { return SG.el("td", {}, SG.el("span", { class: "badge" + (kind ? " " + kind : ""), text: text })); }
  function statusKind(u) {
    return { active: "default", pending: "pending", invited: "pending", unverified: "pending", disabled: "failed", rejected: "failed" }[u.status] || "";
  }

  function label(u) { return window.SGAdminLogic.userLabel(u); }

  function load() {
    var f = byId("filter");
    var qs = "?page=" + page + "&page_size=" + pageSize;
    ["type", "status", "q"].forEach(function (k) { if (f[k].value.trim()) { qs += "&" + k + "=" + encodeURIComponent(f[k].value.trim()); } });
    SG.api("GET", "/api/v1/admin/users" + qs).then(function (res) {
      if (!res.ok) { return; }
      total = res.data.total;
      byId("smtp-note").textContent = res.data.smtp_configured
        ? "Invitations are emailed. The link works once and expires in 7 days."
        : "Outgoing email is not set up (see Settings, Email): you will get the link to copy and send yourself.";
      var body = SG.clear(document.querySelector("#users tbody"));
      byId("users-empty").hidden = res.data.users.length > 0;
      res.data.users.forEach(function (u) {
        body.appendChild(SG.el("tr", {},
          SG.el("td", {}, SG.el("a", { href: "/admin/users/" + u.id, text: SG.clean(label(u)) }),
            u.display_name ? SG.el("div", { text: SG.clean(u.display_name) }) : null,
            u.type === "local" && u.email ? SG.el("div", { class: "muted", text: SG.clean(u.email) + (u.email_verified ? "" : " (unverified)") }) : null,
            u.google_linked ? SG.el("div", { class: "muted", text: "Google linked" + (u.google_links > 1 ? " (" + u.google_links + ")" : "") }) : null),
          chip(u.type), chip(u.role), chip(window.SGAdminLogic.statusLabel(u), statusKind(u)),
          chip(u.type === "cloud" ? "Google" : (u.totp_enabled ? "on" : "off"), u.type !== "cloud" && u.totp_enabled ? "default" : ""),
          SG.el("td", { text: String(u.device_count) }), SG.el("td", { text: u.last_seen_ts ? SG.fmtTime(u.last_seen_ts, false) : "never" }),
          actions(u)));
      });
      var pages = Math.max(1, Math.ceil(total / pageSize));
      byId("pageinfo").textContent = "Page " + page + " of " + pages + " (" + total + " users)";
      byId("prev").disabled = page <= 1; byId("next").disabled = page >= pages;
    });
  }

  function strip() {
    SG.api("GET", "/api/v1/admin/overview").then(function (res) {
      if (!res.ok) { return; }
      var u = res.data.users, d = res.data.devices;
      byId("c-users").textContent = u.local + " local / " + u.cloud + " cloud";
      byId("c-pending").textContent = String(u.pending); byId("c-blocked").textContent = String(u.blocked);
      byId("c-online").textContent = String(d.online); byId("c-stale").textContent = String(d.stale + d.unreachable);
      byId("c-dblocked").textContent = String(d.blocked); byId("c-queued").textContent = String(res.data.queued_jobs);
      // the three setup chips (push, Google sign-in, email) are painted by setup_indicators.js from setup-status
    });
  }

  function refresh() { load(); strip(); }

  byId("filter").addEventListener("submit", function (ev) { ev.preventDefault(); page = 1; load(); });
  byId("prev").addEventListener("click", function () { if (page > 1) { page -= 1; load(); } });
  byId("next").addEventListener("click", function () { page += 1; load(); });
  byId("new-user").addEventListener("click", function () { var c = byId("invite-card"); c.hidden = !c.hidden; });
  byId("invite-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    SG.api("POST", "/api/v1/admin/users", { username: f.username.value.trim(), email: f.email.value.trim(), role: f.role.value })
      .then(function (r) {
        if (done(r, r.data && r.data.emailed ? "Invitation emailed." : "Invitation created.")) { f.reset(); }
        refresh();
      });
  });
  SG.wireSecret();
  me = document.body.dataset.me || null;
  refresh();
})();
