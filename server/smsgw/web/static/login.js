(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  function done() { window.location.href = "/"; }

  var offered = false;
  var flow = window.SGLoginFlow.create({
    api: SG.api, errorText: SG.errorText,
    ui: {
      done: done,
      flash: function (m) { SG.flash(m); },
      showSecondStep: function (emailOffered) {
        SG.flash("");
        offered = !!emailOffered;
        byId("login-form").hidden = true;
        byId("lost-box").hidden = true;
        byId("totp-form").hidden = false;
        byId("totp-form").code.focus();
      },
      showEmailRecoverySent: function () {
        byId("lost-email").hidden = true;
        byId("lost-sent").hidden = false;
      },
      showFirstStep: function (m) {
        byId("totp-form").hidden = true;
        byId("lost-box").hidden = true;
        byId("totp-form").reset();
        byId("login-form").hidden = false;
        byId("login-form").password.value = "";
        SG.flash(m);
      },
      showRecoveryNotice: function (n) {
        byId("totp-form").hidden = true;
        byId("recovery-left").textContent = String(n);
        byId("recovery-notice").hidden = false;
      }
    }
  });

  byId("login-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    flow.submitPassword(f.username.value, f.password.value);
  });
  byId("totp-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    flow.submitCode(f.code.value, f.recovery.checked);
  });
  byId("totp-form").recovery.addEventListener("change", function (ev) {
    var f = byId("totp-form");
    f.code.setAttribute("inputmode", ev.target.checked ? "text" : "numeric");
    f.code.setAttribute("autocomplete", ev.target.checked ? "off" : "one-time-code");
    f.code.value = "";
  });
  byId("totp-cancel").addEventListener("click", function () {
    flow.cancel();
    byId("totp-form").hidden = true;
    byId("totp-form").reset();
    byId("login-form").hidden = false;
    byId("login-form").password.value = "";
  });
  byId("totp-lost").addEventListener("click", function () {
    byId("totp-form").hidden = true;
    byId("lost-box").hidden = false;
    byId("lost-email").hidden = !offered;
    byId("lost-noemail").hidden = offered;
    byId("lost-sent").hidden = true;
  });
  byId("lost-send").addEventListener("click", function () { flow.requestEmailRecovery(); });
  byId("lost-back").addEventListener("click", function () {
    byId("lost-box").hidden = true;
    byId("totp-form").hidden = false;
  });
  byId("recovery-continue").addEventListener("click", function () { flow.continueAfterNotice(); });

  var cfgRaw = document.body.dataset.firebaseConfig, btn = byId("google-signin");
  if (cfgRaw && btn && window.firebase) {
    btn.addEventListener("click", function () {
      try {
        if (!window.firebase.apps.length) { window.firebase.initializeApp(JSON.parse(cfgRaw)); }
        var auth = window.firebase.auth();
        auth.signInWithPopup(new window.firebase.auth.GoogleAuthProvider())
          .then(function (cred) { return cred.user.getIdToken(); })
          .then(function (idToken) { return SG.api("POST", "/api/v1/auth/login", { id_token: idToken }); })
          .then(function (res) {
            if (res.ok) { return done(); }
            SG.flash(res.data && res.data.error === "pending_approval"
              ? "Your account is waiting for administrator approval." : "Sign in failed: " + SG.errorText(res));
          })
          .catch(function () { SG.flash("Google sign-in failed."); });
      } catch (e) { SG.flash("Google sign-in is misconfigured."); }
    });
  }
})();
