// Every assumption about the server's phone-approval routes for the extension (spec 2026-12-26 section 9.1) lives here, so the
// extension can be adjusted in one place once the server side is merged. Pure: no DOM, no storage, no network.
//
//   POST /oauth/phone/start                {client_id, identifier, code_challenge, code_challenge_method:"S256", key_thumbprint, label}
//        -> 200 {request_id, poll_secret, number_to_match (or number), expires_in, poll_interval_ms?}   (as the web phone sign-in start)
//   GET  /oauth/phone/<id>/status          X-Login-Secret -> 200 {status, expires_in, resend_in}       (as the web status)
//   POST /oauth/phone/<id>/complete        X-Login-Secret, JSON {} | {code} | {recovery_code}
//        -> 200 {code, expires_in}  (an authorization code, never a token)  |  200 {totp_required:true, email_recovery, challenge}
//   POST /oauth/token                      redirect_uri = "urn:smsgw:phone" (the rest is section 3.3, see client.oauthToken)
//
// The spec defines no resend or cancel route for the extension: Resend is a new start for the same identifier (the server
// supersedes the older pending request, as for the web flow) and Cancel only forgets the request here (it expires on its own).
// "Lost your authenticator?" uses the web login's email-recovery route with the half-login challenge of the totp answer.
// Never log or display the poll secret, the verifier, the code or the challenge.
(function (root) {
  "use strict";
  var REDIRECT_URI = "urn:smsgw:phone";
  var START = "/oauth/phone/start";
  var EMAIL_RECOVERY = "/api/v1/auth/login/totp/email-recovery";
  var SECRET_HEADER = "X-Login-Secret";
  var POLL_DEFAULT_MS = 2000;

  function statusPath(id) { return "/oauth/phone/" + encodeURIComponent(id) + "/status"; }
  function completePath(id) { return "/oauth/phone/" + encodeURIComponent(id) + "/complete"; }

  // p: {clientId, identifier, challenge, thumbprint, label}
  function startBody(p) {
    var b = { client_id: p.clientId, identifier: String(p.identifier), code_challenge: p.challenge, code_challenge_method: "S256", key_thumbprint: p.thumbprint };
    if (p.label) { b.label = p.label; }
    return b;
  }

  // The start answer -> {id, secret, number, expiresIn, intervalMs}, or null when it is not usable.
  function parseStart(d) {
    if (!d || typeof d !== "object") { return null; }
    var number = d.number_to_match != null ? d.number_to_match : d.number;
    var expires = Number(d.expires_in);
    if (typeof d.request_id !== "string" || !d.request_id || typeof d.poll_secret !== "string" || !d.poll_secret ||
        number == null || !/^\d{1,3}$/.test(String(number)) || !(expires > 0)) { return null; }
    var iv = Number(d.poll_interval_ms);
    return { id: d.request_id, secret: d.poll_secret, number: Number(number), expiresIn: Math.min(Math.floor(expires), 900),
      intervalMs: iv >= 500 && iv <= 30000 ? iv : POLL_DEFAULT_MS };
  }

  // Polling ends on any status but "pending". "approved" / "awaiting_code": call complete. "completed" means another tab
  // finished this request (the code went there): treated as unknown here.
  var TERMINAL = { approved: 1, awaiting_code: 1, denied: 1, expired: 1, cancelled: 1, superseded: 1, completed: 1, suspended: 1 };
  function isTerminal(status) { return !!TERMINAL[status]; }

  // The complete answer -> {code} | {totp:true, emailRecovery, challenge} | null (not usable).
  function parseComplete(d) {
    if (!d || typeof d !== "object") { return null; }
    if (d.totp_required === true) { return { totp: true, emailRecovery: !!d.email_recovery, challenge: typeof d.challenge === "string" && d.challenge ? d.challenge : null }; }
    if (typeof d.code === "string" && d.code) { return { code: d.code }; }
    return null;
  }

  // extra: {} | {code} | {recovery_code}
  function completeBody(extra) {
    extra = extra || {};
    if (extra.recovery_code) { return { recovery_code: String(extra.recovery_code) }; }
    if (extra.code) { return { code: String(extra.code) }; }
    return {};
  }

  // Error wording for the three routes (and email recovery). Generic: never says whether an account or a phone exists.
  function describe(status, code) {
    if (code === "phone_signin_disabled") { return "This server does not offer sign-in with your phone."; }
    if (code === "invalid_identifier") { return "Enter an email address or a mobile number."; }
    if (code === "setup_required") { return "The server is not set up yet."; }
    if (status === 429 || code === "rate_limited") { return "Too many attempts. Wait a minute and try again."; }
    if (status === 401) { return "That code was not accepted."; }
    if (status === 410) { return "The request expired. Start again."; }
    if (status === 404 || status === 405) { return "This sign-in request is no longer valid. Start again."; }
    if (status === 409) { return "This sign-in request cannot be completed. Start again."; }
    if (status === 422) { return "The server refused the sign-in request (" + code + ")."; }
    if (status >= 500) { return "The server had a problem. Try again later."; }
    return "Sign-in failed (" + code + "). Try again.";
  }

  var po = {
    REDIRECT_URI: REDIRECT_URI, START: START, EMAIL_RECOVERY: EMAIL_RECOVERY, SECRET_HEADER: SECRET_HEADER, POLL_DEFAULT_MS: POLL_DEFAULT_MS,
    statusPath: statusPath, completePath: completePath, startBody: startBody, parseStart: parseStart, isTerminal: isTerminal,
    parseComplete: parseComplete, completeBody: completeBody, describe: describe
  };
  if (typeof module !== "undefined" && module.exports) { module.exports = po; } else { root.SGPhoneOAuth = po; }
})(typeof self !== "undefined" ? self : this);
