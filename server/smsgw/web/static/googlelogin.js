// Google sign-in logic, DOM-free so it runs under node (tests/web/js/googlelogin.test.js).
//   env.api(method, path, body) -> Promise<{status, ok, data}>
//   env.sdk  = { init(webConfig), signIn() -> Promise<idToken> }   (the vendored Firebase bundle, window.SGFirebase)
//   env.ui   = { flash(msg), done(res), busy(bool) }
// The popup must open inside the user's click (Safari and strict popup blockers drop the user-activation after any
// network round trip). So init() does the network work on page load (fetch the public web config, initialise the SDK
// and let it warm its helper iframe) and click() calls sdk.signIn() SYNCHRONOUSLY, before anything asynchronous.
(function (root) {
  "use strict";
  var MESSAGES = {
    "auth/popup-blocked": "The browser blocked the Google sign-in popup. Allow popups for this site and try again.",
    "auth/popup-closed-by-user": "Google sign-in was cancelled (the popup was closed).",
    "auth/cancelled-popup-request": "Google sign-in was cancelled.",
    "auth/unauthorized-domain": "This server's address is not an authorised domain in Firebase. An administrator must add it under Firebase console, Authentication, Settings, Authorized domains.",
    "auth/operation-not-allowed": "The Google provider is not enabled in Firebase. An administrator must enable it under Authentication, Sign-in method.",
    // the SDK raises auth/invalid-api-key ONLY for an empty key or one containing ":"; a wrong or restricted key
    // arrives from Google as "auth/api-key-not-valid.please-pass-a-valid-api-key." (matched by prefix below)
    "auth/invalid-api-key": "The Firebase Web API key saved on this server is empty or malformed. An administrator must check the apiKey in the Authentication settings.",
    "auth/api-key-not-valid": "Google rejected the Firebase Web API key saved on this server: it is wrong, or it is restricted so it cannot be used for web sign-in. An administrator must check the apiKey in the Authentication settings.",
    "auth/network-request-failed": "Could not reach Google. Check the network connection and try again."
  };
  // exact code, or the code followed by "." and a suffix (Firebase appends the explanation to some codes)
  function messageFor(code) {
    if (typeof code !== "string") { return null; }
    var k = code.indexOf(".") < 0 ? code : code.slice(0, code.indexOf("."));
    return Object.prototype.hasOwnProperty.call(MESSAGES, k) ? MESSAGES[k] : null;
  }
  var SERVER = {
    pending_approval: "Your account is waiting for administrator approval.",
    signup_disabled: "Signups are closed and this Google account has no invitation. Open your invitation link and press the Google button, or ask an admin to invite this address.",
    google_email_unverified: "Google has not verified the email address of this Google account, so it cannot be used to accept an invitation. Verify the address with Google or choose another Google account.",
    invitation_expired: "This invitation is no longer valid (it was already used, replaced, revoked or has expired). Ask an administrator to send a new invitation.",
    google_already_linked: "This Google account already belongs to an account on this server, so it cannot accept this invitation. Open the invitation link again and choose another Google account.",
    setup_required: "This server has not been set up yet."
  };

  // signup_disabled names the caller's OWN Google address (masked by the server) and explains the invitation route
  function serverMessage(code, data) {
    if (code === "signup_disabled" && data && typeof data.google_email === "string" && data.google_email) {
      return "You signed in as " + data.google_email + ". Signups are closed and this Google account has no " +
        "invitation. Open your invitation link and press the Google button, or ask an admin to invite this address.";
    }
    return SERVER[code] || "Sign in failed.";
  }

  // env.endpoint / env.serverMessage (optional): where the ID token goes and how its errors read. The security page's
  // "Link a Google account" (googlelink.js) reuses this flow with POST /api/v1/account/google.
  function create(env) {
    var ui = env.ui, state = "idle", initPromise = null;     // idle | loading | ready | unconfigured | nosdk | failed
    var endpoint = env.endpoint || "/api/v1/auth/login/firebase", explainServer = env.serverMessage || serverMessage;

    function init() {
      if (!env.sdk) { state = "nosdk"; return Promise.resolve(state); }
      state = "loading";
      initPromise = env.api("GET", "/api/v1/auth/firebase-config").then(function (cfg) {
        if (!cfg || !cfg.ok || !cfg.data || !cfg.data.enabled || !cfg.data.config) { state = "unconfigured"; return state; }
        env.sdk.init(cfg.data.config);
        state = "ready";
        return state;
      }).catch(function () { state = "failed"; return state; });
      return initPromise;
    }

    function explain() {
      if (state === "loading" || state === "idle") { ui.flash("Google sign-in is still loading. Wait a moment and try again."); }
      else if (state === "unconfigured") { ui.flash("Google sign-in is not configured or not enabled on this server."); }
      else if (state === "nosdk") { ui.flash("The Google sign-in script is not available on this server (SDK bundle not vendored)."); }
      else { ui.flash("Could not load the Google sign-in settings. Reload the page and try again."); init(); }
    }

    function click() {
      if (state !== "ready") { explain(); return Promise.resolve(); }
      var attempt;
      try { attempt = env.sdk.signIn(); }                    // synchronous: still inside the click's user activation
      catch (e) { attempt = Promise.reject(e); }
      ui.busy(true);
      return attempt.then(function (idToken) {
        return env.api("POST", endpoint, { id_token: idToken });
      }).then(function (res) {
        if (res.ok) { return ui.done(res); }
        var e = res.data && res.data.error;
        return ui.flash(explainServer(e, res.data));
      }).catch(function (err) {
        var code = err && err.code;
        ui.flash(messageFor(code) || "Google sign-in failed.");
      }).then(function () { ui.busy(false); });
    }

    return { init: init, click: click, state: function () { return state; } };
  }

  if (typeof module !== "undefined" && module.exports) { module.exports = { create: create }; }
  else { root.SGGoogleLogin = { create: create }; }
})(this);
