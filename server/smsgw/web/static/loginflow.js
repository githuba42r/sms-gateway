// Two-step sign-in logic, DOM-free so it runs under node (tests/web/js/loginflow.test.js).
//   env.api(method, path, body) -> Promise<{status, ok, data}>;  env.errorText(res)
//   env.ui: done(res), showSecondStep(emailRecoveryOffered), showFirstStep(msg), flash(msg), showRecoveryNotice(remaining),
//           showEmailRecoverySent()
(function (root) {
  "use strict";
  function create(env) {
    var ui = env.ui, challenge = null, last = null;          // last: the sign-in answer (its role and link_google)

    function fail(res) {
      var e = res.data && res.data.error;
      ui.flash(e === "pending_approval" ? "Your account is waiting for administrator approval."
        : e === "google_required" ? "This server requires Google sign-in for your account: use the Google button."
        : "Sign in failed: " + env.errorText(res));
    }

    function submitPassword(username, password) {
      return env.api("POST", "/api/v1/auth/login", { username: username, password: password }).then(function (res) {
        if (res.ok && res.data && res.data.totp_required && res.data.challenge) {
          challenge = res.data.challenge;
          return ui.showSecondStep(res.data.email_recovery === true);
        }
        return res.ok ? ui.done(res) : fail(res);
      });
    }

    function submitCode(value, isRecovery) {
      var v = String(value || "").trim();
      if (!challenge || !v) { return Promise.resolve(); }
      var body = { challenge: challenge };
      if (isRecovery) { body.recovery_code = v; } else { body.code = v.replace(/\s+/g, ""); }
      return env.api("POST", "/api/v1/auth/login/totp", body).then(function (res) {
        if (res.ok) {
          challenge = null;
          var left = res.data && res.data.recovery_codes_remaining;
          last = res;
          return typeof left === "number" ? ui.showRecoveryNotice(left) : ui.done(res);
        }
        if (res.data && (res.data.error === "challenge_expired" || res.data.error === "invalid_challenge")) {
          challenge = null;
          return ui.showFirstStep("That sign-in attempt timed out. Enter your password again.");
        }
        return ui.flash("Code not accepted: " + env.errorText(res));
      });
    }

    // "Lost your authenticator?": asks for an emailed recovery link. The answer is deliberately generic (the
    // server does not say whether the account has a verified address), so the UI only ever says "if ...".
    function requestEmailRecovery() {
      if (!challenge) { return Promise.resolve(); }
      return env.api("POST", "/api/v1/auth/login/totp/email-recovery", { challenge: challenge }).then(function (res) {
        if (res.ok) { return ui.showEmailRecoverySent(); }
        var e = res.data && res.data.error;
        if (e === "challenge_expired" || e === "invalid_challenge") {
          challenge = null;
          return ui.showFirstStep("That sign-in attempt timed out. Enter your password again.");
        }
        if (res.status === 429) { return ui.flash("Too many recovery emails requested. Try again later, or use a recovery code."); }
        return ui.flash("Could not request a recovery link: " + env.errorText(res));
      });
    }

    function cancel() { challenge = null; }
    function continueAfterNotice() { ui.done(last); }

    // invitation claim banner "Cancel": drops the signed claim cookie server side. A failure (network, API) keeps the banner,
    // re-enables the control and reports in the aria-live region, so Cancel can simply be pressed again.
    var CLAIM_FAIL = "Could not cancel the invitation. Try again.";
    function cancelClaim() {
      ui.claimBusy(true);
      var p;
      try { p = Promise.resolve(env.api("DELETE", "/api/v1/auth/invite/claim")); } catch (e) { p = Promise.reject(e); }
      return p.then(function (res) {
        if (!res || !res.ok) { return ui.flash(CLAIM_FAIL); }
        ui.claimCancelled();
        ui.flash("The invitation was set aside. You can open the invitation link again at any time.");
      }).catch(function () {
        ui.flash(CLAIM_FAIL);
      }).then(function () { ui.claimBusy(false); });
    }

    return { submitPassword: submitPassword, submitCode: submitCode, requestEmailRecovery: requestEmailRecovery, cancel: cancel,
             continueAfterNotice: continueAfterNotice, cancelClaim: cancelClaim };
  }

  // Where to go after signing in: the page's ``next`` (already checked by the server, /login?next=...) only when it is a
  // same-origin path; anything else (absolute, scheme-relative, backslashes, whitespace) falls back to the role's home page.
  function safeNext(v) {
    if (typeof v !== "string" || v.length > 2048 || !/^\/[\x21-\x7e]*$/.test(v)) { return null; }
    if (v.indexOf("//") === 0 || v.indexOf("\\") !== -1) { return null; }
    return v;
  }
  function landing(next, role) { return safeNext(next) || (role === "admin" ? "/admin/users" : "/"); }

  var api = { create: create, safeNext: safeNext, landing: landing };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGLoginFlow = api; }
})(this);
