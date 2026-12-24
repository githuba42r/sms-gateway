(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var page = 1, pageSize = 50, total = 0, me = null;

  function showLink(link) {
    byId("secret").textContent = link;
    byId("secret-box").hidden = false;
    byId("copy-secret").onclick = function (ev) { SG.copyText(link, ev.target); };
  }

  function done(res, okMsg) {
    if (!res.ok) { SG.flash(SG.errorText(res)); return false; }
    SG.flash(okMsg, "ok");
    if (res.data && res.data.invite_link) { showLink(res.data.invite_link); }
    return true;
  }

  function act(label, cls, fn) {
    return SG.el("button", { type: "button", class: "small " + cls, text: label, onclick: fn });
  }

  function post(u, path, verb, msg, confirmText) {
    return function () {
      if (confirmText && !window.confirm(confirmText)) { return; }
      SG.api(verb, path, {}).then(function (r) { done(r, msg); refresh(); });
    };
  }

  function actions(u) {
    var cell = SG.el("td", { class: "actions" });
    var name = SG.clean(u.username), base = "/api/v1/admin/users/" + u.id;
    var builders = {
      "details": function () { return SG.el("a", { class: "button small secondary", href: "/admin/users/" + u.id, text: "Details" }); },
      "approve": function () { return act("Approve", "", post(u, "/api/v1/admin/accounts/" + u.id + "/approve", "POST", "Account approved.")); },
      "reject": function () { return act("Reject", "danger", post(u, "/api/v1/admin/accounts/" + u.id + "/reject", "POST", "Account rejected.", "Reject " + name + "?")); },
      "resend": function () { return act("Resend", "secondary", post(u, base + "/resend-invite", "POST", "Invitation sent again; earlier links no longer work.")); },
      "revoke": function () { return act("Revoke", "danger", post(u, base + "/invite", "DELETE", "Invitation revoked.", "Revoke the invitation for " + name + "? The account is removed.")); },
      "block": function () { return act("Block", "danger", post(u, base + "/block", "POST", "User blocked.", "Block " + name + "? Their sessions, API keys, devices and webhooks stop working immediately. Reversible.")); },
      "unblock": function () { return act("Unblock", "secondary", post(u, base + "/unblock", "POST", "User unblocked.")); },
      "disable-2fa": function () { return act("Disable 2FA", "danger", post(u, base + "/disable-totp", "POST", "Two-factor authentication disabled.", "Turn off two-factor authentication for " + name + "? This is logged.")); }
    };
    window.SGAdminLogic.userActions(u, me).forEach(function (id) { cell.appendChild(builders[id]()); });
    return cell;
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
            u.type === "local" && u.email ? SG.el("div", { class: "muted", text: SG.clean(u.email) + (u.email_verified ? "" : " (unverified)") }) : null),
          SG.el("td", { text: u.type }), SG.el("td", { text: u.role }), SG.el("td", { text: window.SGAdminLogic.statusLabel(u) }),
          SG.el("td", { text: u.type === "cloud" ? "Google" : (u.totp_enabled ? "on" : "off") }),
          SG.el("td", { text: String(u.device_count) }), SG.el("td", { text: u.last_seen_ts ? SG.fmtTime(u.last_seen_ts, false) : "never" }),
          actions(u)));
      });
      var pages = Math.max(1, Math.ceil(total / pageSize));
      byId("pageinfo").textContent = "Page " + page + " of " + pages + " (" + total + " users)";
      byId("prev").disabled = page <= 1; byId("next").disabled = page >= pages;
    });
  }

  function chip(id, text, good) {
    var n = byId(id); n.textContent = text;
    if (n.parentNode && n.parentNode.classList) { n.parentNode.classList.add(good ? "good" : "bad"); n.parentNode.classList.remove(good ? "bad" : "good"); }
  }

  function strip() {
    SG.api("GET", "/api/v1/admin/overview").then(function (res) {
      if (!res.ok) { return; }
      var u = res.data.users, d = res.data.devices, s = res.data.services;
      byId("c-users").textContent = u.local + " local / " + u.cloud + " cloud";
      byId("c-pending").textContent = String(u.pending); byId("c-blocked").textContent = String(u.blocked);
      byId("c-online").textContent = String(d.online); byId("c-stale").textContent = String(d.stale + d.unreachable);
      byId("c-dblocked").textContent = String(d.blocked); byId("c-queued").textContent = String(res.data.queued_jobs);
      chip("c-fcm", s.fcm ? "configured" : "not configured", s.fcm);
      chip("c-auth", s.firebase_auth ? "on" : "off", s.firebase_auth);
      chip("c-smtp", s.smtp ? "configured" : "not configured", s.smtp);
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
