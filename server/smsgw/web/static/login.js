(function () {
  "use strict";
  var SG = window.SG;
  function done() { window.location.href = "/"; }
  function fail(res) {
    SG.flash(res.data && res.data.error === "pending_approval"
      ? "Your account is waiting for administrator approval." : "Sign in failed: " + SG.errorText(res));
  }
  document.getElementById("login-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var f = ev.target;
    SG.api("POST", "/api/v1/auth/login", { username: f.username.value, password: f.password.value })
      .then(function (res) { return res.ok ? done() : fail(res); });
  });
  var cfgRaw = document.body.dataset.firebaseConfig, btn = document.getElementById("google-signin");
  if (cfgRaw && btn && window.firebase) {
    btn.addEventListener("click", function () {
      try {
        if (!window.firebase.apps.length) { window.firebase.initializeApp(JSON.parse(cfgRaw)); }
        var auth = window.firebase.auth();
        auth.signInWithPopup(new window.firebase.auth.GoogleAuthProvider())
          .then(function (cred) { return cred.user.getIdToken(); })
          .then(function (idToken) { return SG.api("POST", "/api/v1/auth/login", { id_token: idToken }); })
          .then(function (res) { return res.ok ? done() : fail(res); })
          .catch(function () { SG.flash("Google sign-in failed."); });
      } catch (e) { SG.flash("Google sign-in is misconfigured."); }
    });
  }
})();
