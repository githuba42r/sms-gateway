// "Your account" dialog (templates/_account_dialog.html): opened by the signed-in name in the header. A modal <dialog>
// (showModal makes the page behind inert); Tab is kept inside, Escape or the close button closes it and focus returns to the
// header button. Panels (name: every account; password, email, two-factor: local accounts) replace the overview one at a time, with a Back button in the bar.
// Requests, checks and messages come from accountmodel.js; switching two-factor on and off from totpflow.js (the same flow
// as the Account security page). Closing clears every typed password, code, secret and recovery code from the dialog.
(function () {
  "use strict";
  var SG = window.SG, M = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var dlg = byId("account-dialog"), opener = byId("account-open");
  if (!dlg || !opener || opener.tagName !== "BUTTON") { return; }
  var manage = dlg.getAttribute("data-manage") === "1", role = dlg.getAttribute("data-role");
  var status = byId("acct-status"), back = byId("acct-back"), title = byId("acct-title");
  var PANELS = ["acct-profile", "acct-password", "acct-email-form", "acct-2fa"];
  var facts = { role: role, has_password: byId("acct-methods").getAttribute("data-password") === "1",
                google: byId("acct-methods").getAttribute("data-google") === "1", phone: false,
                email: null, email_verified: false, can_verify: false, totp: null };
  var panelOpener = null;

  function say(msg, warn) {
    status.textContent = msg || "";
    status.classList.toggle("is-warn", !!warn);
  }
  function codesShown() { var c = byId("acct-codes"); return !!c && !c.hidden; }

  // ---- facts ----
  function render() {
    byId("acct-methods").textContent = M.signInMethods(facts).join(", ");
    if (!manage) { return; }
    byId("acct-email").textContent = M.emailText(facts);
    var hint = M.emailHint(facts), h = byId("acct-email-hint");
    h.textContent = hint || "";
    h.hidden = !hint;
    byId("acct-2fa-state").textContent = M.twoFactorText(facts.totp);
  }
  function refresh() {
    if (!manage) { render(); return Promise.resolve(); }
    var calls = [SG.api("GET", "/api/v1/account/security"), SG.api("GET", "/api/v1/account/email")];
    if (dlg.getAttribute("data-phone") === "1" && role === "user") { calls.push(SG.api("GET", "/api/v1/account/mobile")); }
    return Promise.all(calls).then(function (r) {
      if (r[0].ok && r[0].data) { facts.totp = r[0].data; }
      if (r[1].ok && r[1].data) {
        facts.email = r[1].data.email; facts.email_verified = !!r[1].data.email_verified; facts.can_verify = !!r[1].data.can_verify;
      }
      if (r[2] && r[2].ok && r[2].data) {
        var p = r[2].data.phone_signin || {};
        facts.phone = !!p.enabled && (p.approving_devices || []).length > 0;
      }
      render();
    });
  }

  // ---- panels ----
  function showPanel(id, from) {
    say("");
    panelOpener = from || null;
    byId("acct-overview").hidden = true;
    PANELS.forEach(function (p) { var n = byId(p); if (n) { n.hidden = p !== id; } });
    back.hidden = false;
    var h = byId(id).querySelector("h3");
    if (h) { h.focus(); }
  }
  function showOverview(msg) {
    PANELS.forEach(function (p) { var n = byId(p); if (n) { n.hidden = true; } });
    byId("acct-overview").hidden = false;
    back.hidden = true;
    say(msg || "");
    var to = panelOpener;
    panelOpener = null;
    (to && !to.hidden ? to : title).focus();
  }
  function formError(form, msg) { var e = form.querySelector(".form-error"); if (e) { e.textContent = msg || ""; } }
  function codeBox(form, on) {
    var box = form.querySelector(".acct-code");
    if (box) { box.hidden = !on; }
  }
  function wipe() {
    PANELS.forEach(function (p) {
      var n = byId(p);
      if (!n) { return; }
      Array.prototype.forEach.call(n.querySelectorAll("form"), function (f) { f.reset(); formError(f, ""); });
      if (n.tagName === "FORM") { n.reset(); formError(n, ""); }
    });
    if (manage) { clearSecret(); clearCodes(); byId("acct-2fa-really").hidden = true; }
  }

  // ---- open / close ----
  function open() {
    wipe();
    showOverview("");
    if (typeof dlg.showModal === "function") { dlg.showModal(); } else { dlg.setAttribute("open", ""); }
    title.focus();
    refresh();
  }
  function close() {
    if (codesShown()) {                 // the recovery codes are shown once: never lose them to a stray Escape
      say("Save your recovery codes first, then press “I have saved them”.", true);
      byId("acct-codes-done").focus();
      return;
    }
    if (dlg.open) { dlg.close(); } else { dlg.removeAttribute("open"); }
  }
  opener.addEventListener("click", open);
  byId("acct-close").addEventListener("click", close);
  back.addEventListener("click", function () {
    if (codesShown()) { return close(); }       // same guard: Back would hide the codes as well
    wipe();
    showOverview("");
  });
  dlg.addEventListener("cancel", function (ev) { ev.preventDefault(); close(); });     // Escape
  dlg.addEventListener("close", function () {
    wipe();
    showOverview("");
    if (document.body.contains(opener)) { opener.focus(); }
  });
  function focusables() {
    return Array.prototype.filter.call(dlg.querySelectorAll("button, a[href], input, select, textarea, [tabindex]"), function (n) {
      return !n.disabled && n.getAttribute("tabindex") !== "-1" && n.getClientRects().length > 0;
    });
  }
  dlg.addEventListener("keydown", function (ev) {
    if (ev.key !== "Tab") { return; }          // keep Tab inside (some browsers let it reach the browser UI)
    var f = focusables(), first = f[0], last = f[f.length - 1];
    if (!f.length) { return; }
    if (ev.shiftKey && (document.activeElement === first || !dlg.contains(document.activeElement) || document.activeElement === title)) {
      ev.preventDefault(); last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
  });

  // ---- name: display name and username (every account) ----
  var prof = byId("acct-profile"), dnCell = byId("acct-display-name"), unCell = byId("acct-username");
  function current() { return { display_name: dnCell.getAttribute("data-value") || "", username: unCell.getAttribute("data-value") }; }
  byId("acct-open-profile").addEventListener("click", function (ev) {
    var cur = current();
    prof.display_name.value = cur.display_name;
    prof.username.value = cur.username;
    codeBox(prof, false);
    showPanel("acct-profile", ev.currentTarget);
  });
  prof.username.addEventListener("input", function () {   // the code is asked for only when the username changes
    codeBox(prof, prof.username.value.trim() !== current().username && !!(facts.totp && facts.totp.totp_enabled));
  });
  prof.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var v = M.profileChange({ displayName: prof.display_name.value, username: prof.username.value, current: current(),
                              password: prof.password ? prof.password.value : "", code: prof.code ? prof.code.value : "",
                              recovery: prof.recovery ? prof.recovery.checked : false, hasPassword: facts.has_password,
                              totpOn: !!(facts.totp && facts.totp.totp_enabled) });
    if (v.error) { return formError(prof, M.localMessage(v.error)); }
    if (v.none) { return showOverview("Nothing to change."); }
    formError(prof, "");
    var btn = byId("acct-profile-save");
    btn.disabled = true; SG.setBusy(btn, true, "Saving your name");
    SG.api("PUT", "/api/v1/account/profile", v.body).then(function (r) {
      btn.disabled = false; SG.setBusy(btn, false);
      if (!r.ok) { return formError(prof, M.errorMessage("profile", r)); }
      var d = r.data || {};
      dnCell.setAttribute("data-value", d.display_name || "");
      dnCell.textContent = d.display_name || "none";
      unCell.setAttribute("data-value", d.username);
      unCell.textContent = d.username;
      var label = opener.querySelector(".btn-text");         // the header button names the account
      if (label) { label.textContent = d.username; }
      ["aria-label", "title", "data-tip"].forEach(function (a) { opener.setAttribute(a, "Your account: " + d.username); });
      prof.reset();
      showOverview((d.changed || []).indexOf("username") >= 0 ? "Saved. Sign in with your new username from now on." : "Saved.");
    });
  });

  if (!manage) { return; }

  // ---- password ----
  var pw = byId("acct-password");
  byId("acct-open-password").addEventListener("click", function (ev) {
    codeBox(pw, facts.totp && facts.totp.totp_enabled);
    showPanel("acct-password", ev.currentTarget);
  });
  pw.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var totpOn = !!(facts.totp && facts.totp.totp_enabled);
    var v = M.passwordChange({ current: pw.current.value, next: pw.next.value, confirm: pw.confirm.value,
                               code: pw.code.value, recovery: pw.recovery.checked, totpOn: totpOn });
    if (v.error) { return formError(pw, M.localMessage(v.error)); }
    formError(pw, "");
    var btn = byId("acct-password-save");
    btn.disabled = true; SG.setBusy(btn, true, "Changing your password");
    SG.api("POST", "/api/v1/account/password", v.body).then(function (r) {
      btn.disabled = false; SG.setBusy(btn, false);
      if (!r.ok) { return formError(pw, M.errorMessage("password", r)); }
      pw.reset();
      showOverview("Password changed. Every other browser was signed out.");
    });
  });

  // ---- email ----
  var em = byId("acct-email-form");
  byId("acct-open-email").addEventListener("click", function (ev) {
    byId("acct-email-fields").hidden = !facts.can_verify;
    byId("acct-email-note").textContent = facts.can_verify
      ? "A link is sent to the new address; nothing changes until you open it. Password recovery emails go to a verified address only."
      : "This server cannot send email, so the address cannot be changed or verified here.";
    codeBox(em, facts.totp && facts.totp.totp_enabled);
    showPanel("acct-email-form", ev.currentTarget);
  });
  em.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var v = M.emailChange({ email: em.email.value, password: em.password.value, code: em.code.value,
                            recovery: em.recovery.checked, totpOn: !!(facts.totp && facts.totp.totp_enabled) });
    if (v.error) { return formError(em, M.localMessage(v.error)); }
    formError(em, "");
    var btn = byId("acct-email-send");
    btn.disabled = true; SG.setBusy(btn, true, "Sending the verification link");
    SG.api("POST", "/api/v1/account/email", v.body).then(function (r) {
      btn.disabled = false; SG.setBusy(btn, false);
      if (!r.ok) { return formError(em, M.errorMessage("email", r)); }
      em.reset();
      showOverview((r.data && r.data.message) || "Verification link sent.");
    });
  });

  // ---- two-factor ----
  var offForm = byId("acct-2fa-off"), confirmForm = byId("acct-2fa-confirm");
  function render2fa() {
    var on = !!(facts.totp && facts.totp.totp_enabled);
    byId("acct-2fa-status").textContent = M.twoFactorText(facts.totp);
    byId("acct-2fa-start").hidden = on || !byId("acct-2fa-enrol").hidden;
    offForm.hidden = !on;
  }
  function clearSecret() {
    byId("acct-totp-secret").textContent = "";
    SG.clear(byId("acct-qr"));
    byId("acct-2fa-enrol").hidden = true;
  }
  function clearCodes() {
    byId("acct-codes-list").textContent = "";
    byId("acct-codes").hidden = true;
  }
  var qrReady = null;
  function loadQr() {                         // the QR library is only needed here: fetched the first time (same origin)
    if (window.SGQr) { return Promise.resolve(); }
    if (qrReady) { return qrReady; }
    function script(src) {
      return new Promise(function (ok, bad) {
        var s = document.createElement("script");
        s.src = src; s.onload = ok; s.onerror = bad;
        document.head.appendChild(s);
      });
    }
    qrReady = script("/static/vendor/qrcode.js").then(function () { return script("/static/qrdraw.js"); });
    qrReady.catch(function () { qrReady = null; });
    return qrReady;
  }
  var flow = window.SGTotpFlow.create({
    api: SG.api,
    ui: {
      enrolStarted: function (secret, uri) {
        byId("acct-totp-secret").textContent = secret;
        byId("acct-2fa-start").hidden = true;
        byId("acct-2fa-enrol").hidden = false;
        confirmForm.code.focus();
        loadQr().then(function () { window.SGQr.draw(byId("acct-qr"), uri); }, function () {
          formError(confirmForm, "The QR code could not be drawn; type the secret into your app.");
        });
      },
      activated: function (codes) {
        confirmForm.reset();
        clearSecret();
        byId("acct-codes-list").textContent = codes.join("\n");
        byId("acct-codes").hidden = false;
        say("Two-factor authentication is on. Every other browser was signed out.");
        byId("acct-codes-copy").focus();
        refresh().then(render2fa);
      },
      disabled: function () {
        offForm.reset();
        byId("acct-2fa-really").hidden = true;
        refresh().then(function () { render2fa(); say("Two-factor authentication is off."); });
      },
      regenerated: function () {},
      failed: function (op, r) {
        if (op === "confirm") { return formError(confirmForm, M.errorMessage("totp-on", r)); }
        if (op === "disable") { byId("acct-2fa-really").hidden = true; return formError(offForm, M.errorMessage("totp-off", r)); }
        say(M.errorMessage("totp-on", r), true);
      }
    }
  });
  byId("acct-open-2fa").addEventListener("click", function (ev) {
    render2fa();
    showPanel("acct-2fa", ev.currentTarget);
  });
  byId("acct-2fa-begin").addEventListener("click", function () { say(""); flow.begin(); });
  confirmForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    formError(confirmForm, "");
    flow.confirm(confirmForm.code.value);
  });
  byId("acct-codes-copy").addEventListener("click", function (ev) { SG.copyText(byId("acct-codes-list").textContent, ev.currentTarget); });
  byId("acct-codes-done").addEventListener("click", function () {
    clearCodes();
    say("");
    render2fa();
    byId("acct-2fa-title").focus();
  });
  offForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    formError(offForm, "");
    if (!offForm.password.value || !offForm.code.value.trim()) { return formError(offForm, "Enter your password and a code."); }
    var really = byId("acct-2fa-really");
    if (really.hidden) {                      // the first press only asks (no browser confirm box): a second press turns it off
      really.hidden = false;
      return;
    }
    flow.disable(offForm.password.value, offForm.code.value, offForm.recovery.checked);
  });
})();
