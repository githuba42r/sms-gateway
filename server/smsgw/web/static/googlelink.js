// /login?link=google (google_link.html): links another Google account to the signed-in account. The Firebase popup flow is
// googlelogin.js, unchanged (config fetched and SDK initialised on page load, the popup opened synchronously in the click); only
// the ID token goes to POST /api/v1/account/google instead of the sign-in endpoint.
(function () {
  "use strict";
  var SG = window.SG, M = window.SGGoogleLinksModel;
  var btn = document.getElementById("google-signin");
  if (!btn || !window.SGGoogleLogin) { return; }
  var google = window.SGGoogleLogin.create({
    api: SG.api, sdk: window.SGFirebase, endpoint: "/api/v1/account/google",
    serverMessage: function (code) { return M.errorText(code) || "The Google account was not linked."; },
    ui: {
      flash: function (m) { SG.flash(m); },
      done: function () { window.location.href = "/account/security?google=linked#google-accounts"; },
      busy: function (b) { btn.disabled = !!b; SG.setBusy(btn, !!b, "Linking the Google account: finish in the Google window"); }
    }
  });
  google.init();
  btn.addEventListener("click", function () { google.click(); });
})();
