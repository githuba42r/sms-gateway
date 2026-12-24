// Entry point bundled by tools/vendor_firebase.sh into static/vendor/firebase/firebase-auth.bundle.js.
// Exposes one function used by static/login.js: SGFirebase.signIn(webConfig) -> Promise<Firebase ID token>.
import { getApps, initializeApp } from "firebase/app";
import { GoogleAuthProvider, getAuth, signInWithPopup } from "firebase/auth";

window.SGFirebase = {
  signIn: function (config) {
    var app = getApps().length ? getApps()[0] : initializeApp(config);
    return signInWithPopup(getAuth(app), new GoogleAuthProvider()).then(function (cred) {
      return cred.user.getIdToken();
    });
  }
};
