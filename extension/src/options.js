(function () {
  "use strict";
  var api = window.browser || window.chrome, C = window.SGClient, $ = function (id) { return document.getElementById(id); };
  // The token itself is never shown; only the server and the key's thumbprint prefix.
  function show(v) {
    var on = C.signedIn(v);
    $("binding").textContent = on ? "Signed in, tied to this browser (key " + String(v.thumbprint).slice(0, 8) + "). Server: " + v.server + "." : "Not signed in.";
    $("signin").hidden = on; $("signout").hidden = !on;
  }
  C.load().then(show);
  $("signin").onclick = function () { api.tabs.create({ url: api.runtime.getURL("src/signin.html") }); };
  $("signout").onclick = async function () {
    var r = await C.signOut();
    show(await C.load());
    $("status").textContent = r.revoked ? "Signed out. The token was revoked on the server." : "Signed out on this device. The server could not be reached, so revoke the token in the web app (Extension tokens) if you still need to.";
    $("status").className = r.revoked ? "ok" : "";
    $("signin").focus();
  };
})();
