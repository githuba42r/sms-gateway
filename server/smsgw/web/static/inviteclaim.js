// Invitation "Continue with Google" logic, DOM-free so it runs under node (tests/web/js/inviteclaim.test.js).
//   env.api(method, path, body) -> Promise<{status, ok, data}>
//   env.ui  = { flash(msg), busy(bool), redirect(url) }
// POSTs the claim (the server validates the invitation token without consuming it and sets a short-lived signed
// cookie), then goes to /login where Google sign-in happens. Nothing from the response is used as a redirect target.
(function (root) {
  "use strict";
  var LOGIN = "/login";
  var DEAD = "This invitation link is invalid, was already used or has expired. Ask the administrator to send a new one.";

  function messageFor(res) {
    var d = (res && res.data) || {};
    if (d.error === "invalid_or_expired") { return DEAD; }
    if (res && res.status === 429) { return "Too many attempts. Wait a while and try again."; }
    if (res && res.status === 0) { return "Could not reach the server. Check the connection and try again."; }
    return "Could not start Google sign-in for this invitation.";
  }

  function create(env) {
    var busy = false;
    function claim(token) {
      if (busy) { return Promise.resolve(); }
      busy = true;
      env.ui.busy(true);
      return env.api("POST", "/api/v1/auth/invite/claim", { token: token }).then(function (res) {
        if (res && res.ok) { env.ui.redirect(LOGIN); return; }
        env.ui.flash(messageFor(res));
      }).catch(function () {
        env.ui.flash(messageFor(null));
      }).then(function () { busy = false; env.ui.busy(false); });
    }
    return { claim: claim, messageFor: messageFor };
  }

  if (typeof module !== "undefined" && module.exports) { module.exports = { create: create, messageFor: messageFor }; }
  else { root.SGInviteClaim = { create: create, messageFor: messageFor }; }
})(this);
