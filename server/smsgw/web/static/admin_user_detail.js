(function () {
  "use strict";
  var SG = window.SG, A = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var id = document.body.dataset.accountId, base = "/api/v1/admin/users/" + encodeURIComponent(id);
  var own = document.body.dataset.own === "1";   // your own record: the pencil opens the same "Your account" dialog the header does
  var editCard = byId("ue-profile");            // the edit controls on the page: every account except your own (useredits.py)
  var current = null, hasPassword = false;      // the user as last loaded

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
      current = u; hasPassword = !!res.data.has_password; current.local_password_allowed = res.data.local_password_allowed;
      byId("u-name").textContent = SG.clean(u.display_name || (u.type === "cloud" && u.email ? u.email : u.username));
      var dl = SG.clear(byId("u-facts"));
      fact(dl, "Type", u.type === "cloud" ? "Cloud (Google sign-in)" : "Local (username and password)");
      fact(dl, "Display name", SG.clean(u.display_name || "-"));
      fact(dl, "Username", SG.clean(u.username)); fact(dl, "Email", SG.clean(u.email ? u.email + (u.email_verified ? "" : " (not verified)") : "-"));
      fact(dl, "Role", u.role); fact(dl, "Status", u.status === "disabled" ? "blocked" : u.status);
      var googleOnly = u.type === "cloud" && !hasPassword;      // a Google account WITH a local password has two-factor for that password
      fact(dl, "Local password", hasPassword ? "set" : "not set");
      fact(dl, "Two-factor", googleOnly ? "handled by Google" : (u.totp_enabled ? "on" : "off"));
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
      var acts = SG.clear(byId("u-actions")), lastAdmin = !!res.data.last_admin;
      function guard(b) {       // the last active administrator can be neither blocked nor deleted (the server refuses too)
        if (lastAdmin) { b.disabled = true; b.title = "The last active administrator cannot be blocked or deleted"; }
        return b;
      }
      if (u.status === "active") {
        acts.appendChild(guard(btn("ban", "Block this user", "danger", function () {
          if (!window.confirm("Block this user? Sessions, API keys, devices and webhooks stop immediately. Reversible.")) { return; }
          call("POST", "/api/v1/admin/users/" + id + "/block", {}, "User blocked."); })));
      }
      if (u.status === "disabled") {
        acts.appendChild(btn("unlock", "Unblock this user", "default", function () { call("POST", "/api/v1/admin/users/" + id + "/unblock", {}, "User unblocked."); }));
      }
      acts.appendChild(guard(btn("trash", "Delete this user", "danger", function () {
        var typed = window.prompt("Deleting removes the account with its devices, messages, webhooks and API keys. This cannot be undone.\n\nType the username or email to confirm:");
        if (typed === null) { return; }
        call("DELETE", "/api/v1/admin/users/" + id, { confirm: typed }, "User deleted.", function () { window.location.href = "/admin/users"; }); })));
      byId("devices-card").hidden = u.role === "admin";      // administrators have no devices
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

  // ---------------- Edit details (another account) ----------------
  var prof = byId("ue-profile"), pw = byId("ue-password"), totpPanel = byId("ue-totp-reset-panel");
  var gPanel = byId("ue-google-reset-panel"), gTarget = null, gOpener = null;
  function formError(form, msg) { var e = form === prof ? byId("ue-profile-error") : form.querySelector(".form-error"); if (e) { e.textContent = msg || ""; } }
  // the result of an edit is written next to its card, inside the window (the toast would sit behind the modal backdrop)
  function say(card, msg, warn) {
    Array.prototype.forEach.call(document.querySelectorAll(".ue-status"), function (n) { n.textContent = ""; n.classList.remove("is-warn"); });
    var n = byId("ue-st-" + card);
    if (n) { n.textContent = msg || ""; n.classList.toggle("is-warn", !!warn); }
    SG.flash(msg, warn ? "error" : "ok");
  }
  function meter() {      // the three-bar strength of the typed password (pwstrength.js)
    var box = byId("ue-pw-box");
    if (window.SGPwStrength && box) { window.SGPwStrength.update(box, pw.new_password.value, [current && current.username, current && current.email].filter(Boolean)); }
  }
  function busy(b, on, label) { b.disabled = on; SG.setBusy(b, on, label); }

  function renderEdit(u, links) {
    prof.display_name.value = u.display_name || "";
    prof.username.value = u.username;
    prof.email.value = u.email || "";
    byId("ue-totp-reset-open").hidden = !u.totp_enabled;
    // a Google-only account has no password: the card offers to add a local one, if the server allows it. The administrator
    // types it (it is never mailed and never shown again) and tells the person.
    var allowed = current && current.local_password_allowed !== false;
    byId("ue-password-heading").textContent = hasPassword ? "Local password" : "Add a local password";
    byId("ue-pw-state").textContent = hasPassword ? "A local password is set. The fields below replace it." : "No local password is set.";
    byId("ue-password-note").textContent = !allowed
      ? "Google sign-in is required on this server, so this Google-only account cannot get a local password."
      : (hasPassword ? "Setting a new password signs out every browser signed in to this account and clears its failed sign-in attempts. No email is sent: tell the person the new password yourself."
                     : "This account signs in with Google only. A local password lets the person sign in with a username and password as well. No email is sent: tell the person the password yourself.");
    pw.hidden = !allowed;
    var googleOnly = u.type === "cloud" && !hasPassword;
    byId("ue-2fa-state").textContent = googleOnly ? "handled by Google" : (u.totp_enabled ? "on" : "off");
    byId("ue-2fa-note").textContent = googleOnly
      ? "This account has no local password, so Google handles two-step verification for it. Once it has a local password, the person can set up two-factor authentication for it."
      : (u.type === "cloud" ? "This Google account has a local password, so two-factor authentication applies to that password. "
                            : "") + (u.totp_enabled ? "The shield with a slash turns two-factor authentication off at once (for a person who lost their authenticator)."
                                                     : "Two-factor authentication is off. Only the person can switch it on, from their own account settings.");
    byId("ue-totp-reset-open").hidden = !u.totp_enabled;
    var parts = [];
    if (links.length) { parts.push("Google (" + links.length + " linked account" + (links.length === 1 ? "" : "s") + ")"); }
    if (hasPassword) { parts.push("local password (username and password" + (u.totp_enabled ? ", with a two-factor code" : "") + ")"); }
    byId("ue-methods").textContent = "Sign-in methods: " + (parts.length ? parts.join(" and ") : "none") + "." +
      (!hasPassword && links.length ? " This account signs in with Google only; there is no local password." : "") +
      (hasPassword && links.length ? " Two-factor authentication protects the local password; Google sign-in uses Google's own verification." : "");
    renderGoogle(links);
  }
  function renderGoogle(links) {
    if (own || !byId("u-google")) { return; }      // your own Google accounts are in your account settings
    var list = SG.clear(byId("ue-google-list")), note = byId("ue-google-note");
    byId("ue-google-none").hidden = links.length > 0;
    var short = links.length === 1 && !(hasPassword && current && current.email);
    note.hidden = !short;
    note.textContent = short ? "Before the last Google account can be unlinked this account needs " +
      [hasPassword ? "" : "a password", current && current.email ? "" : "an email address"].filter(Boolean).join(" and ") +
      ": set a password (Password card) and add an email address (Email card)." : "";
    links.forEach(function (l) {
      var meta = l.via + ", linked " + SG.fmtTime(l.linked_ts, false) + "; last sign-in: " +
                 (l.last_used_ts ? SG.fmtTime(l.last_used_ts, false) : "never");
      list.appendChild(SG.el("li", { class: "google-link-row" }, SG.el("strong", { text: linkLabel(l) }), " ",
        SG.el("span", { class: "muted", text: meta }), " ",
        SG.iconButton({ icon: "unlink", label: "Unlink the Google account " + linkLabel(l), kind: "danger",
                        attrs: { "data-link-id": l.id }, onclick: function (ev) { askUnlink(l, ev.currentTarget); } })));
    });
  }

  // One immediate change (DELETE of the two-factor or of a Google link): the result is written next to its card.
  function change(b, verb, path, card, label, saved, after) {
    busy(b, true, label);
    SG.api(verb, base + path).then(function (r) {
      busy(b, false);
      if (after) { after(); }
      say(card, r.ok ? saved : A.errorMessage(card === "2fa" ? "totp-off" : card, r), !r.ok);
      load();
    });
  }

  if (editCard) {
    var eDlg = byId("edit-dialog"), eOpen = byId("ue-open-settings");
    eOpen.addEventListener("click", function () {
      if (typeof eDlg.showModal === "function") { eDlg.showModal(); } else { eDlg.setAttribute("open", ""); }
      byId("edit-title").focus();
    });
    function closeEdit() {
      formError(prof, ""); pw.reset(); meter(); totpPanel.hidden = true; gPanel.hidden = true;
      if (eDlg.open) { eDlg.close(); }
    }
    byId("edit-close").addEventListener("click", closeEdit);
    eDlg.addEventListener("cancel", function (ev) { ev.preventDefault(); closeEdit(); });
    eDlg.addEventListener("close", function () { eOpen.focus(); });
    prof.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var v = A.adminProfile({ displayName: prof.display_name.value, username: prof.username.value, email: prof.email.value,
                               current: current || {} });
      if (v.error) { return formError(prof, A.localMessage(v.error)); }
      formError(prof, "");
      if (v.none) { return say("name", "Nothing to change."); }
      var b = byId("ue-profile-save");
      busy(b, true, "Saving the changes");
      SG.api("PUT", base + "/profile", v.body).then(function (r) {
        busy(b, false);
        if (!r.ok) { return formError(prof, A.errorMessage("profile", r)); }
        var note = byId("ue-email-pending"), named = (r.data.changed || []).filter(function (f) { return f !== "email"; }).length > 0;
        var pending = "Pending: a verification link was sent to " + (r.data.pending_email || "the new address") +
                      ". The current email address stays until it is confirmed.";
        note.textContent = r.data.email_pending ? pending : "";
        note.hidden = !r.data.email_pending;
        say(named ? "name" : "email", named ? "Saved: the name details were changed." + (r.data.email_pending ? " " + pending : "") : pending);
        load();
      });
    });

    // set a new password at once (never mailed); the typed passwords are cleared whatever happens
    pw.new_password.addEventListener("input", function () { meter(); });
    pw.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var v = A.adminPassword({ next: pw.new_password.value, confirm: pw.confirm_password.value });
      var err = byId("ue-password-error");
      err.textContent = "";
      if (v.error) { err.textContent = A.localMessage(v.error); return; }
      var b = byId("ue-password-save"), had = hasPassword;
      busy(b, true, "Setting the new password");
      SG.api("POST", base + "/password", v.body).then(function (r) {
        busy(b, false);
        pw.reset(); meter();
        if (!r.ok) { return say("password", A.errorMessage("password", r), true); }
        say("password", (had ? "Saved: the password was changed." : "Saved: a local password is now set.") +
            " Every browser signed in to this account was signed out. Tell the person the new password yourself; no email is sent.");
        load();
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
      change(b, "DELETE", "/totp", "2fa", "Turning off two-factor authentication", "Saved: two-factor authentication was turned off. Every browser signed in to this account was signed out.",
             function () { totpPanel.hidden = true; });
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
      change(b, "DELETE", "/google/" + encodeURIComponent(t.id), "google", "Unlinking the Google account", "Saved: the Google account was unlinked.",
             function () { gPanel.hidden = true; gTarget = null; });
    });
  }
  function askUnlink(l, opener) {
    if (current && byId("ue-google-list").children.length === 1 && !(hasPassword && current.email)) {
      return say("google", A.errorMessage("google", { status: 409, data: { error: "needs_credentials" } }), true);
    }
    gTarget = l; gOpener = opener;
    byId("ue-google-reset-name").textContent = linkLabel(l);
    gPanel.hidden = false;
    gPanel.focus();
  }

  // your own record: the gear opens the Account security page in a window (settingsmodal.js)
  var gear = byId("own-open-settings");
  if (gear && window.SGSettingsModal) { gear.addEventListener("click", function () { window.SGSettingsModal.open(gear); }); }   // the same window as the header name

  load();
})();
