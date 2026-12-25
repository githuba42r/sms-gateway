(function () {
  "use strict";
  var C = window.SGClient, $ = function (id) { return document.getElementById(id); };
  C.load().then(function (v) { $("server").value = v.server || ""; $("token").value = v.token || ""; });
  $("signout").onclick = async function () {
    var r = await C.signOut();
    $("token").value = "";
    $("status").textContent = r.revoked ? "Signed out. The token was revoked on the server." : "Signed out on this device. The server could not be reached, so revoke the token in the web app if you still need to.";
    $("status").className = r.revoked ? "ok" : "";
  };
  $("save").onclick = async function () {
    var server = C.normaliseServer($("server").value), token = $("token").value.trim();
    if (!server || !/^smsgw_/.test(token)) { $("status").textContent = "Enter the server and a token starting with smsgw_."; return; }
    if (!(await C.requestAccess(server))) { $("status").textContent = "Access to the server was not granted."; return; }
    await C.save(server, token);
    try { await C.conversations(); $("status").textContent = "Saved. The token works."; $("status").className = "ok"; }
    catch (e) { $("status").textContent = "Saved, but: " + (e.message || "check failed"); $("status").className = ""; }
  };
})();
