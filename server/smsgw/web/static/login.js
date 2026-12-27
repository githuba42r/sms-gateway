(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  function done(res) {
    var role = res && res.data && res.data.account && res.data.account.role;
    // a local sign-in of an account without a Google link: the next pages suggest linking one (googlenudge.js)
    if (res && res.data && res.data.link_google && window.SGGoogleNudge) { window.SGGoogleNudge.arm(); }
    window.location.href = window.SGLoginFlow.landing(document.body.dataset.next, role);
  }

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
      claimBusy: function (b) { var c = byId("claim-cancel"); if (c) { c.disabled = !!b; } },
      claimCancelled: function () { byId("invite-claim-banner").hidden = true; },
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

  // forgotten password: rendered only when the server can send email. The same answer comes back whether or not an account
  // matches, so the page only ever says "if ... a link has been sent".
  var forgot = byId("forgot-form");
  if (forgot) {
    byId("forgot-link").addEventListener("click", function (ev) {
      ev.preventDefault();
      SG.flash("");
      forgot.identifier.value = byId("login-form").username.value.trim();
      byId("login-form").hidden = true;
      byId("forgot-sent").hidden = true;
      forgot.hidden = false;
      byId("forgot-title").focus();
    });
    byId("forgot-back").addEventListener("click", function () {
      forgot.hidden = true;
      byId("login-form").hidden = false;
      byId("login-form").username.focus();
    });
    forgot.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var btn = byId("forgot-send");
      btn.disabled = true; SG.setBusy(btn, true, "Asking for a password reset link");
      SG.api("POST", "/api/v1/auth/password-reset/request", { identifier: forgot.identifier.value.trim() }).then(function (r) {
        btn.disabled = false; SG.setBusy(btn, false);
        if (!r.ok) {
          return SG.flash(r.status === 429 ? "Too many requests. Wait a while and try again." : SG.errorText(r));
        }
        byId("forgot-sent").textContent = (r.data && r.data.message) || "If the account has a verified email address, a link has been sent.";
        byId("forgot-sent").hidden = false;
      });
    });
  }
  // Google sign-in offered: the password form is revealed in place by the subtle "Sign in with a password" link
  var reveal = byId("password-reveal");
  if (reveal) {
    reveal.addEventListener("click", function (ev) {
      ev.preventDefault();
      byId("login-form").hidden = false;
      reveal.setAttribute("aria-expanded", "true");
      byId("password-reveal-row").hidden = true;
      byId("login-form").username.focus();
    });
  }

  // invitation claim banner: "Cancel" drops the signed claim cookie (server side) and the banner
  var cancel = byId("claim-cancel");
  if (cancel) { cancel.addEventListener("click", function () { flow.cancelClaim(); }); }

  // Google sign-in: only wired when the server rendered the button (Firebase enabled + configured + SDK vendored).
  // The public web config is fetched and the SDK initialised on PAGE LOAD (googlelogin.js); the click handler only
  // calls signInWithPopup, synchronously, so the popup opens inside the user's click.
  var btn = byId("google-signin");
  if (btn && document.body.dataset.google === "1") {
    var google = window.SGGoogleLogin.create({
      api: SG.api, sdk: window.SGFirebase,
      ui: { flash: function (m) { SG.flash(m); }, done: done, busy: function (b) { btn.disabled = !!b; SG.setBusy(btn, !!b, "Signing in with Google: finish in the Google window"); } }
    });
    google.init();
    btn.addEventListener("click", function () { google.click(); });
  }
})();
