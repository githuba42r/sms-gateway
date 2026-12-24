(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }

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

  function actions(u) {
    var cell = SG.el("td", { class: "actions" });
    if (u.status === "invited") {
      cell.appendChild(SG.el("button", { type: "button", class: "small secondary", text: "Resend invitation", onclick: function () {
        SG.api("POST", "/api/v1/admin/users/" + u.id + "/resend-invite", {}).then(function (r) {
          done(r, "Invitation sent again; earlier links no longer work."); load(); });
      } }));
      cell.appendChild(SG.el("button", { type: "button", class: "small danger", text: "Revoke", onclick: function () {
        if (!window.confirm("Revoke the invitation for " + SG.clean(u.username) + "? The account is removed.")) { return; }
        SG.api("DELETE", "/api/v1/admin/users/" + u.id + "/invite").then(function (r) { done(r, "Invitation revoked."); load(); });
      } }));
    }
    if (u.status === "active") {
      cell.appendChild(SG.el("button", { type: "button", class: "small danger", text: "Disable account", onclick: function () {
        if (!window.confirm("Disable " + SG.clean(u.username) + "? They can no longer sign in; their data is kept.")) { return; }
        SG.api("POST", "/api/v1/admin/accounts/" + u.id + "/reject", {}).then(function (r) { done(r, "Account disabled."); load(); });
      } }));
    }
    if (u.status === "disabled" || u.status === "rejected") {
      cell.appendChild(SG.el("button", { type: "button", class: "small secondary", text: u.status === "disabled" ? "Re-enable" : "Approve", onclick: function () {
        SG.api("POST", "/api/v1/admin/accounts/" + u.id + "/approve", {}).then(function (r) { done(r, "Account enabled."); load(); });
      } }));
    }
    if (u.totp_enabled) {
      cell.appendChild(SG.el("button", { type: "button", class: "small danger", text: "Disable two-factor", onclick: function () {
        if (!window.confirm("Turn off two-factor authentication for " + SG.clean(u.username) + "? This is logged.")) { return; }
        SG.api("POST", "/api/v1/admin/users/" + u.id + "/disable-totp", {}).then(function (r) { done(r, "Two-factor authentication disabled."); load(); });
      } }));
    }
    return cell;
  }

  function load() {
    SG.api("GET", "/api/v1/admin/users").then(function (res) {
      if (!res.ok) { return; }
      byId("smtp-note").textContent = res.data.smtp_configured
        ? "Invitations are emailed. The link works once and expires in 7 days."
        : "Outgoing email is not set up (see Email): you will get the link to copy and send yourself.";
      var body = SG.clear(document.querySelector("#users tbody"));
      res.data.users.forEach(function (u) {
        body.appendChild(SG.el("tr", {},
          SG.el("td", { text: SG.clean(u.username) }),
          SG.el("td", { text: SG.clean(u.email || "") + (u.email && !u.email_verified ? " (unverified)" : "") }),
          SG.el("td", { text: u.role }), SG.el("td", { text: u.status }), actions(u)));
      });
    });
  }

  byId("invite-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    SG.api("POST", "/api/v1/admin/users", { username: f.username.value.trim(), email: f.email.value.trim(), role: f.role.value })
      .then(function (r) {
        if (done(r, r.data && r.data.emailed ? "Invitation emailed." : "Invitation created.")) { f.reset(); }
        load();
      });
  });
  SG.wireSecret();
  load();
})();
