// Two-step sign-in logic, DOM-free so it runs under node (tests/web/js/loginflow.test.js).
//   env.api(method, path, body) -> Promise<{status, ok, data}>;  env.errorText(res)
//   env.ui: done(), showSecondStep(), showFirstStep(msg), flash(msg), showRecoveryNotice(remaining)
(function (root) {
  "use strict";
  function create(env) {
    var ui = env.ui, challenge = null;

    function fail(res) {
      ui.flash(res.data && res.data.error === "pending_approval"
        ? "Your account is waiting for administrator approval." : "Sign in failed: " + env.errorText(res));
    }

    function submitPassword(username, password) {
      return env.api("POST", "/api/v1/auth/login", { username: username, password: password }).then(function (res) {
        if (res.ok && res.data && res.data.totp_required && res.data.challenge) {
          challenge = res.data.challenge;
          return ui.showSecondStep();
        }
        return res.ok ? ui.done() : fail(res);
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
          return typeof left === "number" ? ui.showRecoveryNotice(left) : ui.done();
        }
        if (res.data && (res.data.error === "challenge_expired" || res.data.error === "invalid_challenge")) {
          challenge = null;
          return ui.showFirstStep("That sign-in attempt timed out. Enter your password again.");
        }
        return ui.flash("Code not accepted: " + env.errorText(res));
      });
    }

    function cancel() { challenge = null; }
    function continueAfterNotice() { ui.done(); }

    return { submitPassword: submitPassword, submitCode: submitCode, cancel: cancel,
             continueAfterNotice: continueAfterNotice };
  }

  if (typeof module !== "undefined" && module.exports) { module.exports = { create: create }; }
  else { root.SGLoginFlow = { create: create }; }
})(this);
