(function () {
  "use strict";
  var C = window.SGClient, $ = function (id) { return document.getElementById(id); };
  // The token itself is never shown for a key-bound token (it is useless elsewhere anyway); only the key's thumbprint prefix.
  function showBinding(v) {
    $("binding").textContent = v.token && v.bound ? "Signed in, tied to this browser (key " + String(v.thumbprint || "").slice(0, 8) + ")." :
      v.token ? "Signed in with an API token." : "";
  }
  C.load().then(function (v) { $("server").value = v.server || ""; $("token").value = v.bound ? "" : (v.token || ""); showBinding(v); });
  $("signout").onclick = async function () {
    var r = await C.signOut();
    $("token").value = ""; showBinding({});
    $("status").textContent = r.revoked ? "Signed out. The token was revoked on the server." : "Signed out on this device. The server could not be reached, so revoke the token in the web app if you still need to.";
    $("status").className = r.revoked ? "ok" : "";
  };
  $("save").onclick = async function () {
    var server = C.normaliseServer($("server").value), token = $("token").value.trim();
    if (!server || !/^smsgw_/.test(token)) { $("status").textContent = "Enter the server and a token starting with smsgw_."; return; }
    var bad = C.serverProblem(server);
    if (bad) { $("status").textContent = bad; $("status").className = ""; return; }
    var prev = await C.load();
    if (prev.server && prev.server !== server && prev.token === token) {
      $("status").textContent = "The server changed, but the token is still the old one. Paste a token created on the new server."; $("status").className = ""; return;
    }
    if (!(await C.requestAccess(server))) { $("status").textContent = "Access to the server was not granted."; return; }
    await C.save(server, token);
    // a pasted token replaces a key-bound one: revoke that one (best effort, with its proof) and delete its key
    if (prev.bound && prev.token !== token) { await C.retire(prev); }
    showBinding(await C.load());
    try { await C.conversations(); $("status").textContent = "Saved. The token works."; $("status").className = "ok"; }
    catch (e) { $("status").textContent = "Saved, but: " + (e.message || "check failed"); $("status").className = ""; }
  };
})();
