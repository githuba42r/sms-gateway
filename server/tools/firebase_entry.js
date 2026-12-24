// Entry point bundled by tools/vendor_firebase.sh into static/vendor/firebase/firebase-auth.bundle.js.
// Exposes the two functions used by static/googlelogin.js (through login.js):
//   SGFirebase.init(webConfig)  initialise app + auth on page load and warm the popup helper iframe
//   SGFirebase.signIn()         open the Google popup; MUST be called synchronously from the click handler
import { getApps, initializeApp } from "firebase/app";
import { GoogleAuthProvider, browserPopupRedirectResolver, getAuth, getRedirectResult, signInWithPopup } from "firebase/auth";

var auth = null;

window.SGFirebase = {
  init: function (config) {
    var app = getApps().length ? getApps()[0] : initializeApp(config);
    auth = getAuth(app);
    // Loads the auth helper iframe now (the slow part), so the later popup does not wait for it.
    getRedirectResult(auth, browserPopupRedirectResolver).catch(function () {});
  },
  signIn: function () {
    if (!auth) { return Promise.reject({ code: "sg/not-initialised" }); }
    return signInWithPopup(auth, new GoogleAuthProvider(), browserPopupRedirectResolver).then(function (cred) {
      return cred.user.getIdToken();
    });
  }
};
