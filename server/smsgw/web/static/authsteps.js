// DOM-free view-model for the "Login security setup" steps on /admin/auth: Firebase console deep links built from the
// saved project id and the "You're done when ..." lines, driven by real server state. Runs under node
// (tests/web/js/authsteps.test.js) and in the browser (window.SGAuthSteps).
(function (root) {
  "use strict";

  var PROJECT_ID = /^[a-z][a-z0-9-]{4,28}[a-z0-9]$/;
  var DASH = " — ";

  function validProjectId(id) { return typeof id === "string" && PROJECT_ID.test(id); }

  // Specific links only for a well-formed project id (it ends up in an href); otherwise the generic ones.
  function deepLinks(projectId) {
    var p = validProjectId(projectId) ? projectId : "_";
    return {
      specific: p !== "_",
      providers: "https://console.firebase.google.com/project/" + p + "/authentication/providers",
      general: "https://console.firebase.google.com/project/" + p + "/settings/general",
      domains: "https://console.firebase.google.com/project/" + p + "/authentication/settings"
    };
  }

  // auth = GET /api/v1/admin/auth; ctx = { sdkVendored: bool, smtp: bool|null, publicEnabled: bool|null (the public
  // GET /api/v1/auth/firebase-config answer: what the login page itself will use) }.
  function view(auth, ctx) {
    var a = auth || {}, c = ctx || {};
    var local = { done: true, text: "✓ Local sign-in is on" + DASH + "it cannot be turned off from the UI." };

    var invites = c.smtp === true ? "invitation emails are sent"
      : c.smtp === false ? "SMTP is not configured, so after you create an account you copy its one-time invitation link yourself"
      : "invitations are created from the Users page";
    var signup = { done: true, text: "✓ " + (a.signup_enabled
      ? "Signup is open; new accounts " + (a.signup_requires_approval ? "wait for your approval" : "are active immediately")
      : "Signup is invite only; you create accounts from the Users page") + DASH + invites + "." };

    var configured = !!a.firebase_configured;
    var gConfig = configured
      ? { done: true, text: "✓ Web config saved" + DASH + "project " + a.project_id }
      : { done: false, text: "Not done yet: enter the project ID and the four values of the Web app and press Save." };
    var gEnabled = a.firebase_enabled && configured
      ? { done: true, text: "✓ Firebase authentication is on" + DASH + "project " + a.project_id }
      : { done: false, text: a.firebase_enabled
          ? "Enabled but incomplete: save the full Web app config."
          : "Not done yet: tick Enable Google sign-in and press Save." };

    var gLogin;
    if (c.sdkVendored === false) {
      gLogin = { done: false, text: "Not done yet: the Firebase script bundle is not vendored on this server (run server/tools/vendor_firebase.sh)." };
    } else if (c.publicEnabled === true) {
      gLogin = { done: true, text: "✓ The login page now shows “Sign in with Google”. Open it in a private window to see it." };
    } else {
      gLogin = { done: false, text: "Not done yet: the login page shows “Sign in with Google” once the config is saved and Firebase authentication is on." };
    }
    var allDone = gConfig.done && gEnabled.done && gLogin.done;
    return { local: local, signup: signup, gConfig: gConfig, gEnabled: gEnabled, gLogin: gLogin, allDone: allDone,
             links: deepLinks(a.project_id) };
  }

  // The three signup policies are stored as two booleans (signup_enabled, signup_requires_approval).
  function signupPolicy(a) {
    a = a || {};
    return !a.signup_enabled ? "invite" : (a.signup_requires_approval ? "approval" : "anyone");
  }
  function signupBody(policy) {
    if (policy === "anyone") { return { signup_enabled: true, signup_requires_approval: false }; }
    if (policy === "approval") { return { signup_enabled: true, signup_requires_approval: true }; }
    if (policy === "invite") { return { signup_enabled: false, signup_requires_approval: false }; }
    return null;
  }

  var api = { validProjectId: validProjectId, deepLinks: deepLinks, view: view, signupPolicy: signupPolicy, signupBody: signupBody };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGAuthSteps = api; }
})(this);
