// Two-factor (TOTP) self-service, DOM-free so it runs under node (tests/web/js/totpflow.test.js). One flow for both places that
// switch two-factor on and off: the Account security page (security.js) and the account dialog (accountdialog.js). The flow
// keeps no secret: the enrolment secret and the recovery codes go straight to the UI, which shows them once and clears them.
//   env.api(method, path, body) -> Promise<{status, ok, data}>
//   env.ui: enrolStarted(secret, otpauthUri), activated(recoveryCodes), disabled(), regenerated(recoveryCodes),
//           pending(data, op) (optional: the server emailed a confirmation link, 202 {pending, email, expires_in}; nothing changes
//           until it is approved; op "confirm" = turning on, "disable" = turning off),
//           failed(op, res)  with op "begin" | "confirm" | "disable" | "regenerate"
(function (root) {
  "use strict";
  var M = (typeof module !== "undefined" && module.exports) ? require("./accountmodel.js") : root.SGAccount;

  function create(env) {
    var ui = env.ui, busy = false;

    function run(op, path, body, ok) {
      if (busy) { return Promise.resolve(false); }      // a double click must not start a second enrolment
      busy = true;
      return env.api("POST", path, body).then(function (res) {
        busy = false;
        if (!res.ok) { ui.failed(op, res); return false; }
        ok((res && res.data) || {}, op);
        return true;
      });
    }

    // the password plus the authenticator code, or a recovery code (explicit toggle: the lost-device path). No password at all
    // (undefined / null: the change is confirmed by an emailed link instead) sends nothing.
    function reauth(password, code, isRecovery) {
      if (password === undefined || password === null) { return {}; }
      var b = { password: String(password || "") }, f = M.factor(code, !!isRecovery);
      Object.keys(f).forEach(function (k) { b[k] = f[k]; });
      return b;
    }

    return {
      begin: function () {
        return run("begin", "/api/v1/account/totp/begin", {}, function (d) { ui.enrolStarted(d.secret, d.otpauth_uri); });
      },
      confirm: function (code) {
        return run("confirm", "/api/v1/account/totp/confirm", { code: String(code || "").replace(/\s+/g, "") },
          function (d, op) { return d.pending && ui.pending ? ui.pending(d, op) : ui.activated(d.recovery_codes || []); });
      },
      disable: function (password, code, isRecovery) {
        return run("disable", "/api/v1/account/totp/disable", reauth(password, code, isRecovery),
          function (d, op) { return d.pending && ui.pending ? ui.pending(d, op) : ui.disabled(); });
      },
      regenerate: function (password, code, isRecovery) {
        return run("regenerate", "/api/v1/account/totp/recovery-codes", reauth(password, code, isRecovery),
          function (d) { ui.regenerated(d.recovery_codes || []); });
      }
    };
  }

  var api = { create: create };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGTotpFlow = api; }
})(this);
