(function () {
  "use strict";
  var SG = window.SG;
  var token = document.getElementById("link-box").getAttribute("data-token");
  document.getElementById("recover-go").addEventListener("click", function (ev) {
    ev.target.disabled = true;
    SG.api("POST", "/api/v1/auth/totp/recover", { token: token }).then(function (res) {
      if (!res.ok) {
        ev.target.disabled = false;
        return SG.flash("This recovery link is invalid, was already used or has expired. Sign in again and request a new one.");
      }
      // the one-time URL is replaced, not kept in history, then on to the forced "new authenticator" screen
      window.location.replace((res.data && res.data.next) || "/account/security?setup=1");
    });
  });
})();
