(function () {
  "use strict";
  var SG = window.SG, A = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var id = document.body.dataset.accountId, base = "/api/v1/admin/users/" + encodeURIComponent(id);
  var editCard = byId("edit-details");          // "Edit details": every account except your own (useredits.py)
  var current = null;                           // the user as last loaded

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

  function linkLabel(l) { return SG.clean(l.email || "Google account (no email recorded)"); }

  function load() {
    return SG.api("GET", "/api/v1/admin/users/" + id).then(function (res) {
      if (!res.ok) { SG.flash(res.status === 404 ? "This user no longer exists." : SG.errorText(res)); return; }
      var u = res.data.user;
      current = u;
      byId("u-name").textContent = SG.clean(u.display_name || (u.type === "cloud" && u.email ? u.email : u.username));
      var dl = SG.clear(byId("u-facts"));
      fact(dl, "Type", u.type === "cloud" ? "Cloud (Google sign-in)" : "Local (username and password)");
      fact(dl, "Display name", SG.clean(u.display_name || "-"));
      fact(dl, "Username", SG.clean(u.username)); fact(dl, "Email", SG.clean(u.email ? u.email + (u.email_verified ? "" : " (not verified)") : "-"));
      fact(dl, "Role", u.role); fact(dl, "Status", u.status === "disabled" ? "blocked" : u.status);
      fact(dl, "Two-factor", u.type === "cloud" ? "handled by Google" : (u.totp_enabled ? "on" : "off"));
      fact(dl, "Created", SG.fmtTime(u.created_ts, false)); fact(dl, "Last seen", u.last_seen_ts ? SG.fmtTime(u.last_seen_ts, false) : "never");
      // linked Google accounts: each one's email, how it was linked, when, and its last sign-in (with unlink buttons in the
      // Edit details card; on your own record here, which has no such card)
      var links = res.data.google_accounts || [];
      fact(dl, "Google linked", links.length ? (links.length === 1 ? "yes" : "yes, " + links.length + " accounts") : "no");
      if (!editCard) {
        links.forEach(function (l) {
          fact(dl, "Google account", linkLabel(l) + " (" + l.via + "), linked " + SG.fmtTime(l.linked_ts, false) +
               ", last sign-in " + (l.last_used_ts ? SG.fmtTime(l.last_used_ts, false) : "never"));
        });
      }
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
      if (editCard) { renderEdit(u, links); }
    });
  }
  var own = byId("acct-open-here");          // your own record: the same "Your account" dialog the header opens
  if (own) { own.addEventListener("click", function () { var o = byId("account-open"); if (o) { o.click(); } }); }

  // ---------------- Edit details (another account) ----------------
  var prof = byId("ue-profile"), pw = byId("ue-password"), totpPanel = byId("ue-totp-reset-panel");
  var gPanel = byId("ue-google-reset-panel"), gTarget = null, gOpener = null;
  function formError(form, msg) { var e = form.querySelector(".form-error"); if (e) { e.textContent = msg || ""; } }
  function busy(b, on, label) { b.disabled = on; SG.setBusy(b, on, label); }

  function renderEdit(u, links) {
    prof.display_name.value = u.display_name || "";
    prof.username.value = u.username;
    prof.email.value = u.email || "";
    byId("ue-totp-reset-open").hidden = !u.totp_enabled;
    var list = SG.clear(byId("ue-google-list"));
    byId("ue-google-none").hidden = links.length > 0;
    links.forEach(function (l) {
      var meta = l.via + ", linked " + SG.fmtTime(l.linked_ts, false) + "; last sign-in: " +
                 (l.last_used_ts ? SG.fmtTime(l.last_used_ts, false) : "never");
      list.appendChild(SG.el("li", { class: "google-link-row" }, SG.el("strong", { text: linkLabel(l) }), " ",
        SG.el("span", { class: "muted", text: meta }), " ",
        SG.iconButton({ icon: "unlink", label: "Unlink the Google account " + linkLabel(l), kind: "danger",
                        attrs: { "data-link-id": l.id }, onclick: function (ev) { askUnlink(l, ev.currentTarget); } })));
    });
  }

  if (editCard) {
    prof.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var v = A.adminProfile({ displayName: prof.display_name.value, username: prof.username.value, email: prof.email.value,
                               current: current || {} });
      if (v.error) { return formError(prof, A.localMessage(v.error)); }
      formError(prof, "");
      if (v.none) { return SG.flash("Nothing to change.", "ok"); }
      var b = byId("ue-profile-save");
      busy(b, true, "Saving the account details");
      SG.api("PUT", base + "/profile", v.body).then(function (r) {
        busy(b, false);
        if (!r.ok) { return formError(prof, A.errorMessage("profile", r)); }
        var note = byId("ue-email-pending");
        note.textContent = r.data.email_pending ? A.adminProfileSaved({ changed: ["email"], email_pending: true,
                                                                        pending_email: r.data.pending_email }) : "";
        note.hidden = !r.data.email_pending;
        SG.flash(A.adminProfileSaved(r.data), "ok");
        load();
      });
    });

    // set a new password: an in-page panel (no browser dialogs); the typed passwords are cleared whatever happens
    var pwOpener = byId("ue-open-password");
    function closePw() { pw.reset(); formError(pw, ""); pw.hidden = true; pwOpener.focus(); }
    pwOpener.addEventListener("click", function () { pw.hidden = false; byId("ue-password-title").focus(); });
    byId("ue-password-cancel").addEventListener("click", closePw);
    pw.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { closePw(); } });
    pw.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var v = A.adminPassword({ next: pw.next.value, confirm: pw.confirm.value });
      if (v.error) { return formError(pw, A.localMessage(v.error)); }
      var b = byId("ue-password-save");
      busy(b, true, "Setting the new password");
      SG.api("POST", base + "/password", v.body).then(function (r) {
        busy(b, false);
        if (!r.ok) { pw.reset(); return formError(pw, A.errorMessage("password", r)); }
        closePw();
        SG.flash("New password set. Every browser signed in to this account was signed out.", "ok");
      });
    });

    // reset two-factor: two steps (the shield button opens the in-page confirmation)
    var tOpener = byId("ue-totp-reset-open");
    function closeTotp() { totpPanel.hidden = true; if (!tOpener.hidden) { tOpener.focus(); } }
    tOpener.addEventListener("click", function () { totpPanel.hidden = false; totpPanel.focus(); });
    byId("ue-totp-reset-cancel").addEventListener("click", closeTotp);
    totpPanel.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { closeTotp(); } });
    byId("ue-totp-reset-confirm").addEventListener("click", function () {
      var b = byId("ue-totp-reset-confirm");
      busy(b, true, "Turning off two-factor authentication");
      SG.api("DELETE", base + "/totp").then(function (r) {
        busy(b, false);
        totpPanel.hidden = true;
        SG.flash(r.ok ? "Two-factor authentication is off for this account; its browsers were signed out." : A.errorMessage("totp-off", r),
                 r.ok ? "ok" : "error");
        load().then(function () { byId("ue-title").focus(); });
      });
    });

    // unlink a Google account: two steps as well
    function closeUnlink() {
      gPanel.hidden = true; gTarget = null;
      if (gOpener && document.body.contains(gOpener)) { gOpener.focus(); }
    }
    byId("ue-google-reset-cancel").addEventListener("click", closeUnlink);
    gPanel.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { closeUnlink(); } });
    byId("ue-google-reset-confirm").addEventListener("click", function () {
      if (!gTarget) { return; }
      var b = byId("ue-google-reset-confirm"), t = gTarget;
      busy(b, true, "Unlinking the Google account");
      SG.api("DELETE", base + "/google/" + encodeURIComponent(t.id)).then(function (r) {
        busy(b, false);
        gPanel.hidden = true; gTarget = null;
        SG.flash(r.ok ? "The Google account " + linkLabel(t) + " was unlinked." : A.errorMessage("google", r), r.ok ? "ok" : "error");
        load().then(function () { byId("ue-google-list").focus(); });
      });
    });
  }
  function askUnlink(l, opener) {
    gTarget = l; gOpener = opener;
    byId("ue-google-reset-name").textContent = linkLabel(l);
    gPanel.hidden = false;
    gPanel.focus();
  }

  load();
})();
