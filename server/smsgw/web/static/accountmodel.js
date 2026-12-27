// DOM-free model of the account forms (password change, password reset, email, two-factor) shared by the account dialog
// (accountdialog.js), the Account security page (security.js, sessionsecurity.js) and the emailed reset page
// (password_reset.js): request bodies, client-side checks and the messages for the server's error codes. The server
// checks everything again; these only spare a round trip. Runs under node (tests/web/js/accountmodel.test.js) and in the
// browser (window.SGAccount).
(function (root) {
  "use strict";
  var MIN_PASSWORD = 8, MAX_PASSWORD = 1024;

  // The second factor of a form: an explicit "this is a recovery code" toggle (true/false), like the login page; only when a
  // form has no toggle (undefined) is the shape guessed (6 digits = authenticator code). Empty input adds nothing.
  function factor(value, recovery) {
    var v = String(value || "").trim();
    if (!v) { return {}; }
    if (recovery === true) { return { recovery_code: v }; }
    var digits = v.replace(/\s+/g, "");
    if (recovery === false || /^\d{6}$/.test(digits)) { return { code: digits }; }
    return { recovery_code: v };
  }

  function passwordProblem(next, confirm) {
    if (typeof next !== "string" || next.length < MIN_PASSWORD) { return "too_short"; }
    if (next.length > MAX_PASSWORD) { return "too_long"; }
    if (confirm !== undefined && confirm !== next) { return "mismatch"; }
    return null;
  }

  function merge(a, b) { Object.keys(b).forEach(function (k) { a[k] = b[k]; }); return a; }

  // v: {current, next, confirm, code, recovery, totpOn, byEmail}. confirm undefined = the form has no confirmation field (sent
  // only when present, the server then checks it too). byEmail: the change is confirmed by an emailed link, so no current password
  // and no code are asked or sent. {error} or {body} for POST /api/v1/account/password.
  function passwordChange(v) {
    if (!v.byEmail && !v.current) { return { error: "current_required" }; }
    var p = passwordProblem(v.next, v.confirm);
    if (p) { return { error: p }; }
    var body = { new_password: v.next };
    if (!v.byEmail) { body.current_password = v.current; }
    if (v.confirm !== undefined) { body.confirm_password = v.confirm; }
    if (v.totpOn && !v.byEmail) {
      var f = factor(v.code, v.recovery);
      if (!f.code && !f.recovery_code) { return { error: "code_required" }; }
      merge(body, f);
    }
    return { body: body };
  }

  // v: {token, next, confirm, code, recovery, codeShown} for POST /api/v1/auth/password-reset/complete.
  function passwordReset(v) {
    var p = passwordProblem(v.next, v.confirm === undefined ? "" : v.confirm);
    if (p) { return { error: p }; }
    var body = { token: v.token, new_password: v.next, confirm_password: v.confirm };
    if (v.codeShown) {
      var f = factor(v.code, !!v.recovery);
      if (!f.code && !f.recovery_code) { return { error: "code_required" }; }
      merge(body, f);
    }
    return { body: body };
  }

  // v: {email, password, code, recovery, totpOn, byEmail} for POST /api/v1/account/email. byEmail: the account has a verified
  // address, so no password and no code are asked or sent.
  function emailChange(v) {
    var email = String(v.email || "").trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { return { error: "email_invalid" }; }
    if (!v.byEmail && !v.password) { return { error: "current_required" }; }
    var body = { new_email: email };
    if (!v.byEmail) { body.password = v.password; }
    if (v.totpOn && !v.byEmail) {
      var f = factor(v.code, v.recovery);
      if (!f.code && !f.recovery_code) { return { error: "code_required" }; }
      merge(body, f);
    }
    return { body: body };
  }

  // The display-name and username rules of the server (identity.AccountService), for an early message only.
  var MAX_NAME = 100, MAX_USERNAME = 150;
  function nameProblem(displayName, username) {
    if (String(displayName || "").trim().length > MAX_NAME) { return "name_too_long"; }
    if (/[\u0000-\u001f\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069]/.test(String(displayName || ""))) { return "name_control"; }
    var u = String(username || "").trim();
    if (!u) { return "username_required"; }
    if (u.length > MAX_USERNAME) { return "username_too_long"; }
    if (/^firebase:/i.test(u)) { return "username_reserved"; }
    return null;
  }

  // v: {displayName, username, current: {display_name, username}, password, code, recovery, hasPassword, totpOn, byEmail} for
  // PUT /api/v1/account/profile. Only what changed is sent; without byEmail (a change confirmed by an emailed link) a rename needs
  // the password (and a code with two-factor on) when the account has one. {error} | {body} | {none: true} (nothing changed).
  function profileChange(v) {
    var p = nameProblem(v.displayName, v.username);
    if (p) { return { error: p }; }
    var cur = v.current || {}, name = String(v.displayName || "").trim(), user = String(v.username || "").trim(), body = {};
    if (name !== (cur.display_name || "")) { body.display_name = name || null; }
    if (user !== cur.username) {
      body.username = user;
      if (v.hasPassword && !v.byEmail) {
        if (!v.password) { return { error: "current_required" }; }
        body.password = v.password;
      }
      if (v.totpOn && !v.byEmail) {
        var f = factor(v.code, v.recovery);
        if (!f.code && !f.recovery_code) { return { error: "code_required" }; }
        merge(body, f);
      }
    }
    return Object.keys(body).length ? { body: body } : { none: true };
  }

  // Administrator edit of another account (PUT /api/v1/admin/users/<id>/profile). v: {displayName, username, email, current:
  // {display_name, username, email}}. A cleared email is refused (an address cannot be removed, only replaced).
  function adminProfile(v) {
    var p = nameProblem(v.displayName, v.username);
    if (p) { return { error: p }; }
    var cur = v.current || {}, body = {};
    var name = String(v.displayName || "").trim(), user = String(v.username || "").trim(), email = String(v.email || "").trim();
    if (name !== (cur.display_name || "")) { body.display_name = name || null; }
    if (user !== cur.username) { body.username = user; }
    if (email.toLowerCase() !== String(cur.email || "").toLowerCase()) {
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { return { error: cur.email && !email ? "email_required" : "email_invalid" }; }
      body.email = email;
    }
    return Object.keys(body).length ? { body: body } : { none: true };
  }

  // What the administrator is told after a successful profile save. r = the response body.
  function adminProfileSaved(r) {
    var d = r || {}, parts = [];
    var named = (d.changed || []).filter(function (f) { return f !== "email"; });
    if (named.length) { parts.push("Saved."); }
    if (d.email_pending) {
      parts.push("A verification link was sent to the new address" + (d.pending_email ? " (" + d.pending_email + ")" : "") +
                 "; the current address stays until it is confirmed.");
    }
    return parts.length ? parts.join(" ") : "Nothing to change.";
  }

  // v: {next, confirm} for POST /api/v1/admin/users/<id>/password (the confirmation is always required).
  function adminPassword(v) {
    var p = passwordProblem(v.next, v.confirm === undefined ? "" : v.confirm);
    return p ? { error: p } : { body: { new_password: v.next, confirm_password: v.confirm } };
  }

  // ---- what the person is told after a settings change: "Saved: ..." (applied) or "Pending: ..." (waits for an emailed link) ----
  var SAVED = {
    name: "your display name.",
    username: "your username. Sign in with it from now on.",
    password: "your password. Every other browser was signed out.",
    "two-factor-on": "two-factor authentication is on.",
    "two-factor-off": "two-factor authentication is off.",
    "recovery-codes": "new recovery codes. The old ones no longer work.",
    "google-unlinked": "the Google account was unlinked.",
    "password-removed": "the local password and two-factor authentication were removed. You now sign in with Google only.",
    email: "your email address."
  };
  function savedText(what) { return "Saved: " + (SAVED[what] || "your change."); }

  function duration(secs) {
    var s = Number(secs) > 0 ? Number(secs) : 28800;          // every confirmation link lasts 8 hours
    if (s >= 3600 && s % 3600 === 0) { return (s / 3600) + (s === 3600 ? " hour" : " hours"); }
    return Math.max(1, Math.round(s / 60)) + " minutes";
  }
  // d: the 202 body {email: masked address, expires_in: seconds}
  function pendingText(d) {
    var x = d || {};
    return "Pending: a confirmation link was sent to " + (x.email || "your email address") + ". Nothing changes until you open it. " +
           "The change is dropped after " + duration(x.expires_in) + ".";
  }

  // The outcome of a successful request: {pending, kind: "ok" | "warn" (the SG.flash kinds), text}. A 202 or {pending: true} is
  // "waits for the emailed link"; anything else was applied. what: a key of SAVED.
  function outcome(what, res) {
    var d = (res && res.data) || {};
    if ((res && res.status === 202) || d.pending === true) { return { pending: true, kind: "warn", text: pendingText(d) }; }
    return { pending: false, kind: "ok", text: savedText(what) };
  }

  // Shows an outcome next to its card (``node``: a role=status aria-live element, classes acct-status / is-warn) and as a flash.
  // null clears the node. flash(text, kind) is SG.flash.
  function report(node, o, flash) {
    if (node) {
      node.textContent = o ? o.text : "";
      if (node.classList) { node.classList.toggle("is-warn", !!(o && o.pending)); }
    }
    if (o && flash) { flash(o.text, o.kind); }
  }

  var LOCAL = {
    name_too_long: "The display name can have at most " + MAX_NAME + " characters.",
    name_control: "The display name cannot contain line breaks or control characters.",
    username_required: "Enter a username.",
    username_too_long: "The username can have at most " + MAX_USERNAME + " characters.",
    username_reserved: "A username cannot start with “firebase:”.",
    email_required: "An email address can be replaced but not removed.",
    current_required: "Enter your current password.",
    too_short: "The new password needs at least " + MIN_PASSWORD + " characters.",
    too_long: "The new password is too long (at most " + MAX_PASSWORD + " characters).",
    mismatch: "The two new passwords are not the same.",
    code_required: "Enter the code from your authenticator app (or a recovery code).",
    email_invalid: "Enter a valid email address."
  };
  function localMessage(code) { return LOCAL[code] || "Check the form."; }

  // The message for a failed request. op: "password" | "reset" | "approve" (the emailed confirmation link) | "email" | "totp-off" | "totp-on".
  function errorMessage(op, res) {
    var d = (res && res.data) || {}, e = d.error;
    if (res && res.status === 429) { return "Too many attempts. Wait a while and try again."; }
    if (e === "password_mismatch") { return LOCAL.mismatch; }
    if (e === "invalid_password") { return d.detail ? "The new password is not allowed: " + d.detail + "." : "The new password is not allowed."; }
    if (e === "invalid_credentials") {
      return op === "password" ? "Current password or code not accepted." : "Password or code not accepted.";
    }
    if (e === "invalid_code") { return "That code was not accepted."; }
    if (e === "totp_required") { return LOCAL.code_required; }
    if (e === "invalid_or_expired" && op === "approve") {
      return "This link is invalid, was already used or has expired (a change is dropped after 8 hours), or your account changed since it was sent. "
        + "Nothing was changed. Make the change again in your account settings.";
    }
    if (e === "not_applicable") { return "This account has no local password: Google handles its two-step verification."; }
    if (e === "already_enabled") { return "Two-factor authentication is already on for this account."; }
    if (e === "email_not_sent") { return "The confirmation email could not be sent, so nothing was changed. Try again later."; }
    if (e === "invalid_or_expired") { return "This link is invalid, was already used or has expired. Ask for a new one on the sign-in page."; }
    if (e === "smtp_not_configured") { return "This server cannot send email, so the address cannot be changed here."; }
    if (e === "invalid") { return d.detail ? d.detail.charAt(0).toUpperCase() + d.detail.slice(1) + "." : "Check the form."; }
    if (e === "not_enabled") { return "Two-factor authentication is already off."; }
    if (e === "username_taken") { return "That username is taken. Choose another one."; }
    if (e === "email_taken") { return "Another account uses that email address."; }
    if (e === "not_found") { return "Not found: it may already have been changed or removed. Reload the page."; }
    if (e === "nothing_to_change") { return "Nothing to change."; }
    if (e === "cannot_modify_self") { return "Change your own account in the Your account dialog."; }
    if (e === "no_local_password") { return "Google sign-in is required on this server, so this Google-only account cannot get a password."; }
    if (e === "no_google_link") { return "Link a Google account first: it would be the only way to sign in."; }
    if (e === "admin_keeps_password") { return "Administrators keep their local sign-in."; }
    if (e === "needs_credentials") { return "Set a password and an email address first, then the last Google account can be unlinked."; }
    if (e === "last_sign_in_method") { return "This is the account's last way to sign in, so it stays linked."; }
    if (e === "invalid_state") { return d.detail ? d.detail.charAt(0).toUpperCase() + d.detail.slice(1) + "." : "Not possible in the account's current state."; }
    if (e === "enrolment_changed" || e === "no_pending_enrolment") { return "The setup changed meanwhile. Start it again."; }
    if (!res || res.status === 0) { return "Network error: could not reach the server."; }
    return e ? (d.detail ? e + ": " + d.detail : e) : "Request failed (" + res.status + ").";
  }

  // info: {has_password, google, phone} -> the sign-in methods, in a fixed order.
  function signInMethods(info) {
    var out = [];
    if (info && info.has_password) { out.push("Password"); }
    if (info && info.google) { out.push("Google"); }
    if (info && info.phone) { out.push("Phone sign-in"); }
    return out.length ? out : ["None"];
  }

  // info: {email, email_verified}
  function emailText(info) {
    if (!info || !info.email) { return "none"; }
    return info.email + (info.email_verified ? " (verified)" : " (not verified)");
  }

  // An administrator account without a verified address cannot get a forgotten-password email (nor any other):
  // info: {role, has_password, email, email_verified}. null when nothing needs saying.
  function emailHint(info) {
    if (!info || info.role !== "admin" || !info.has_password || (info.email && info.email_verified)) { return null; }
    return info.email
      ? "Your email address is not verified yet: open the link sent to it. Password recovery emails need a verified address."
      : "Add an email address: password recovery emails need a verified address. Without one, a forgotten administrator "
        + "password can only be reset on the server's command line.";
  }

  // status: GET /api/v1/account/security
  function twoFactorText(status) {
    if (!status) { return "unknown"; }
    if (!status.totp_enabled) { return "off"; }
    var n = status.recovery_codes_remaining;
    return "on (" + n + " recovery code" + (n === 1 ? "" : "s") + " left)";
  }

  // the overview's "Google accounts" row: n linked accounts
  function googleCountText(n) {
    n = Number(n) || 0;
    return n === 0 ? "none linked" : n + " linked";
  }

  var api = { factor: factor, passwordChange: passwordChange, passwordReset: passwordReset, emailChange: emailChange,
              localMessage: localMessage, errorMessage: errorMessage, signInMethods: signInMethods, emailText: emailText,
              emailHint: emailHint, twoFactorText: twoFactorText, MIN_PASSWORD: MIN_PASSWORD,
              profileChange: profileChange, adminProfile: adminProfile, adminProfileSaved: adminProfileSaved,
              adminPassword: adminPassword, googleCountText: googleCountText,
              savedText: savedText, pendingText: pendingText, outcome: outcome, report: report };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGAccount = api; }
})(this);
