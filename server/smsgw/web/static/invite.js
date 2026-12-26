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

  // Google sign-in required: the password form (administrator invitations only) waits behind a subtle link
  var reveal = byId("invite-password-reveal");
  if (reveal) {
    reveal.addEventListener("click", function (ev) {
      ev.preventDefault();
      byId("invite-password-box").hidden = false;
      reveal.setAttribute("aria-expanded", "true");
      byId("invite-password-row").hidden = true;
      byId("invite-form").password.focus();
    });
  }

  var gbtn = byId("invite-google");
  if (gbtn) {
    var claimer = window.SGInviteClaim.create({
      api: SG.api,
      ui: { flash: function (m) { SG.flash(m); }, busy: function (b) { gbtn.disabled = !!b; SG.setBusy(gbtn, !!b, "Continuing with Google: finish in the Google window"); },
            redirect: function (url) { window.location.assign(url); } }
    });
    gbtn.addEventListener("click", function () { claimer.claim(token); });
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
          : d.error === "google_required" ? "This server requires Google sign-in for this invitation: use Continue with Google."
          : "Not saved: " + SG.errorText(res));
      }
      f.reset();
      signedIn();
    });
  });
})();
