(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var token = byId("link-box").getAttribute("data-token");

  function signedIn() {
    // the one-time URL must not stay in history: swap it for the app root so it cannot be reused
    try { window.history.replaceState(null, "", "/"); } catch (e) { /* ignore */ }
    byId("invite-form-box").hidden = true;
    byId("invite-done").hidden = false;
  }

  byId("invite-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    if (f.password.value !== f.again.value) { return SG.flash("The two passwords do not match."); }
    SG.api("POST", "/api/v1/auth/invite/accept", { token: token, password: f.password.value }).then(function (res) {
      if (!res.ok) {
        var d = res.data || {};
        return SG.flash(d.error === "invalid_or_expired"
          ? "This invitation link is invalid, was already used or has expired. Ask the administrator to send a new one."
          : "Not saved: " + SG.errorText(res));
      }
      f.reset();
      signedIn();
    });
  });

  var cfgRaw = document.body.dataset.firebaseConfig, btn = byId("google-signin");
  if (cfgRaw && btn && window.firebase) {
    btn.addEventListener("click", function () {
      try {
        if (!window.firebase.apps.length) { window.firebase.initializeApp(JSON.parse(cfgRaw)); }
        window.firebase.auth().signInWithPopup(new window.firebase.auth.GoogleAuthProvider())
          .then(function (cred) { return cred.user.getIdToken(); })
          .then(function (idToken) { return SG.api("POST", "/api/v1/auth/login", { id_token: idToken }); })
          .then(function (res) {
            if (res.ok) { return signedIn(); }
            var e = res.data && res.data.error;
            SG.flash(e === "signup_disabled"
              ? "That Google account does not match the invited email address."
              : "Sign in failed: " + SG.errorText(res));
          })
          .catch(function () { SG.flash("Google sign-in failed."); });
      } catch (e) { SG.flash("Google sign-in is misconfigured."); }
    });
  }
})();
