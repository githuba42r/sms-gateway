// The sign-in tab: the server address, host access for it, then OAuth 2.0 + PKCE in a browser window (identity.launchWebAuthFlow)
// for a token bound to a new key of this browser. All state transitions live in signinmodel.js; the flow itself in client.js.
(function () {
  "use strict";
  var api = window.browser || window.chrome, C = window.SGClient, M = window.SGSigninModel, KS = window.SGKeystore;
  var $ = function (id) { return document.getElementById(id); };
  var S = M.initial({}), lastFocus = null;
  var TITLES = { form: "Sign in", authorizing: "Sign in", exchanging: "Signing in", done: "Signed in" };
  var FOCUS = { server: "server", signin: "oauth", close: "close" };

  function dispatch(ev) { S = M.reduce(S, ev); render(); }

  function render() {
    var p = S.phase, busy = M.isBusy(S);
    $("view-form").hidden = p === "done";
    $("view-done").hidden = p !== "done";
    $("oauth").disabled = busy; $("server").readOnly = busy;
    if (busy) { $("oauth").setAttribute("aria-busy", "true"); } else { $("oauth").removeAttribute("aria-busy"); }
    if ($("server").value !== S.server) { $("server").value = S.server; }
    $("title").textContent = TITLES[p];
    var m = $("msg"); m.textContent = p === "done" ? "Signed in. You can close this tab." : S.message;
    m.hidden = !m.textContent; m.className = p === "done" ? "ok" : "";
    var f = p + ":" + S.focus + ":" + S.message;
    if (f !== lastFocus) { lastFocus = f; if (!busy && $(FOCUS[S.focus])) { $(FOCUS[S.focus]).focus(); } }
  }

  function label() { return C.defaultLabel(navigator.userAgent); }

  async function signIn() {
    if (M.isBusy(S)) { return; }
    var typed = $("server").value, server = C.normaliseServer(typed), bad = C.serverProblem(server);
    dispatch({ type: "edit", server: typed });
    if (bad) { dispatch({ type: "invalid", message: bad }); return; }
    dispatch({ type: "start" });                // the field keeps what was typed, through any failure
    try {
      // First await in the click handler, so the browser still sees the user gesture.
      if (!(await C.requestAccess(server))) { dispatch({ type: "failed", message: "Access to the server was not granted." }); return; }
      await C.oauthSignIn(server, { label: label(), onAuthorized: function () { dispatch({ type: "authorized" }); } });
      dispatch({ type: "completed" });
      setTimeout(closeTab, 2500);
    } catch (e) { dispatch({ type: "failed", message: e && e.message ? e.message : M.MESSAGES.unknown }); }
  }

  function closeTab() { try { api.tabs.getCurrent(function (t) { if (t && t.id != null) { api.tabs.remove(t.id); } else { window.close(); } }); } catch (e) { window.close(); } }

  $("view-form").onsubmit = function (e) { e.preventDefault(); signIn(); };
  $("server").addEventListener("input", function () { dispatch({ type: "edit", server: $("server").value }); });
  $("close").onclick = closeTab;

  async function boot() {
    var cfg = await C.load();
    S = M.initial(cfg); render();       // the last server, remembered after sign out, prefills the field
    // keys left by abandoned sign-ins (older than 10 minutes, so another tab's sign-in in progress keeps its key)
    try { await KS.prune([cfg.thumbprint], 600000); } catch (e) { /* no key storage */ }
  }
  boot();
})();
