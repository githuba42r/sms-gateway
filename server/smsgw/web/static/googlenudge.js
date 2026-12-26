// "Link a Google account" suggestion after a LOCAL sign-in (google-account-linking spec, owner ruling 2026-12-26). The login
// page arms it when the sign-in answer says ``link_google`` (no Google link while Google sign-in is offered); the next app page
// asks GET /api/v1/account/google and, still without a link, shows a small dismissible notice with an icon link to the
// "Google accounts" card. Per browser session only (sessionStorage, every access in try/catch: without storage it never shows).
// The decisions are DOM-free (tests/web/js/googlenudge.test.js); the wiring below runs in the browser only.
(function (root) {
  "use strict";
  var KEY = "sg.googleNudge";
  // never on the sign-in / link pages, nor on Account security (the card itself is there), nor on a page about another user
  var SKIP = ["", "login", "setup", "signup", "invite", "verify-email", "totp-recover", "google-link", "security",
              "admin-user-detail"];     // an administrator reading ANOTHER person's page must not be asked about their own account

  function store(storage) {
    return {
      get: function () { try { return storage ? storage.getItem(KEY) : null; } catch (e) { return null; } },
      set: function (v) { try { if (storage) { storage.setItem(KEY, v); } } catch (e) { /* no storage: no nudge */ } }
    };
  }
  function shouldAsk(page, s) { return SKIP.indexOf(page || "") === -1 && s.get() === "armed"; }
  function shouldShow(data) {
    return !!(data && data.enabled && Array.isArray(data.links) && data.links.length === 0);
  }

  var model = { KEY: KEY, store: store, shouldAsk: shouldAsk, shouldShow: shouldShow };
  if (typeof module !== "undefined" && module.exports) { module.exports = model; return; }

  var s = store((function () { try { return root.sessionStorage; } catch (e) { return null; } })());
  root.SGGoogleNudge = { arm: function () { s.set("armed"); } };

  var SG = root.SG, doc = root.document;
  if (!SG || !doc || !doc.body || !shouldAsk(doc.body.getAttribute("data-page"), s)) { return; }
  s.set("shown");        // once per sign-in: the first page after it, never on every page
  SG.api("GET", "/api/v1/account/google").then(function (r) {
    if (!r.ok || !shouldShow(r.data)) { return; }
    var who = doc.querySelector(".who-name .btn-text"), name = who && who.textContent ? who.textContent.trim() : "";
    var box = SG.el("div", { class: "notice google-nudge", role: "region", "aria-label": "Link a Google account" },
                    SG.el("p", { text: "You are signed in" + (name ? " as " + name : "") + ". Link a Google account to your own account" +
                                       " to sign in with Google next time." }));
    box.appendChild(SG.iconButton({ icon: "google", label: "Link a Google account on the Account security page",
                                    href: "/account/security#google-accounts" }));
    box.appendChild(doc.createTextNode(" "));
    box.appendChild(SG.iconButton({ icon: "x", label: "Dismiss the Google account suggestion", kind: "subtle",
                                    onclick: function () { s.set("dismissed"); box.remove(); } }));
    var main = doc.querySelector("main"), flash = doc.getElementById("flash");
    if (main) { main.insertBefore(box, flash ? flash.nextSibling : main.firstChild); }
  });
})(this);
