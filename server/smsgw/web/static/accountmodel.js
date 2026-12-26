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

  // v: {current, next, confirm, code, recovery, totpOn}. confirm undefined = the form has no confirmation field (sent only when
  // present, the server then checks it too). {error} or {body} for POST /api/v1/account/password.
  function passwordChange(v) {
    if (!v.current) { return { error: "current_required" }; }
    var p = passwordProblem(v.next, v.confirm);
    if (p) { return { error: p }; }
    var body = { current_password: v.current, new_password: v.next };
    if (v.confirm !== undefined) { body.confirm_password = v.confirm; }
    if (v.totpOn) {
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

  // v: {email, password, code, recovery, totpOn} for POST /api/v1/account/email.
  function emailChange(v) {
    var email = String(v.email || "").trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { return { error: "email_invalid" }; }
    if (!v.password) { return { error: "current_required" }; }
    var body = { new_email: email, password: v.password };
    if (v.totpOn) {
      var f = factor(v.code, v.recovery);
      if (!f.code && !f.recovery_code) { return { error: "code_required" }; }
      merge(body, f);
    }
    return { body: body };
  }

  var LOCAL = {
    current_required: "Enter your current password.",
    too_short: "The new password needs at least " + MIN_PASSWORD + " characters.",
    too_long: "The new password is too long (at most " + MAX_PASSWORD + " characters).",
    mismatch: "The two new passwords are not the same.",
    code_required: "Enter the code from your authenticator app (or a recovery code).",
    email_invalid: "Enter a valid email address."
  };
  function localMessage(code) { return LOCAL[code] || "Check the form."; }

  // The message for a failed request. op: "password" | "reset" | "email" | "totp-off" | "totp-on".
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
    if (e === "invalid_or_expired") { return "This link is invalid, was already used or has expired. Ask for a new one on the sign-in page."; }
    if (e === "smtp_not_configured") { return "This server cannot send email, so the address cannot be changed here."; }
    if (e === "invalid") { return d.detail ? d.detail.charAt(0).toUpperCase() + d.detail.slice(1) + "." : "Check the form."; }
    if (e === "not_enabled") { return "Two-factor authentication is already off."; }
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

  var api = { factor: factor, passwordChange: passwordChange, passwordReset: passwordReset, emailChange: emailChange,
              localMessage: localMessage, errorMessage: errorMessage, signInMethods: signInMethods, emailText: emailText,
              emailHint: emailHint, twoFactorText: twoFactorText, MIN_PASSWORD: MIN_PASSWORD };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGAccount = api; }
})(this);
