// The sign-in tab: "Sign in with your account" (OAuth 2.0 + PKCE in a browser window, key-bound token) and phone-approved
// sign-in (number matching, also key-bound). All state transitions live in signinmodel.js.
(function () {
  "use strict";
  var api = window.browser || window.chrome, C = window.SGClient, M = window.SGSigninModel, KS = window.SGKeystore;
  var $ = function (id) { return document.getElementById(id); };
  var S = M.initial(), sess = null, run = 0, ticker = null, lastPhase = null, saving = false, challenge = null;
  var TITLES = { form: "Sign in", starting: "Sign in with your phone", authorizing: "Sign in with your account", exchanging: "Signing in", waiting: "Sign-in pending", completing: "Signing in",
    code: "Enter your code", failed: "Sign-in not completed", done: "Signed in" };

  function dispatch(ev) { S = M.reduce(S, ev); render(); }

  function render() {
    var p = S.phase;
    $("view-form").hidden = !(p === "form" || p === "starting" || p === "authorizing" || p === "exchanging");
    $("view-wait").hidden = !(p === "waiting" || p === "completing");
    $("view-code").hidden = p !== "code";
    $("view-failed").hidden = p !== "failed";
    $("view-done").hidden = p !== "done";
    $("start").disabled = M.isBusy(S); $("oauth").disabled = M.isBusy(S);
    if (p === "starting") { $("start").setAttribute("aria-busy", "true"); } else { $("start").removeAttribute("aria-busy"); }
    if (p === "authorizing" || p === "exchanging") { $("oauth").setAttribute("aria-busy", "true"); } else { $("oauth").removeAttribute("aria-busy"); }
    $("title").textContent = TITLES[p];
    var m = $("msg"); m.textContent = p === "done" ? "Signed in. You can close this tab." : S.message;
    m.hidden = !m.textContent; m.className = p === "done" ? "ok" : "";
    if (p === "waiting" || p === "completing") {
      if ($("number").textContent !== String(S.number)) { $("number").textContent = S.number; }
      $("countdown").textContent = M.clock(S.remaining);
      var r = $("resend"); r.disabled = !M.canResend(S) || p !== "waiting";
      r.textContent = S.resendIn > 0 ? "Resend (" + S.resendIn + " s)" : "Resend";
      $("cancel").disabled = false;
    }
    $("lost").hidden = !(p === "code" && S.emailRecovery && challenge);
    $("code-label").textContent = $("use-recovery").checked ? "Recovery code" : "Authenticator code";
    if (p === "code" && S.codeError) { $("code").setAttribute("aria-invalid", "true"); } else { $("code").removeAttribute("aria-invalid"); }
    if (p === "code" && S.codeError) { m.textContent = S.codeError; m.hidden = false; }
    if (p !== lastPhase) {
      lastPhase = p;
      if (p === "code") { $("code").focus(); } else if (p === "form") { $("identifier").focus(); } else if (p === "failed") { $("restart").focus(); }
      else if (p === "done") { $("close").focus(); } else { $("title").focus(); }
    }
    if (M.isLive(S) && p === "waiting") { startTicker(); } else { stopTicker(); }
  }
  function startTicker() { if (!ticker) { ticker = setInterval(function () { dispatch({ type: "tick" }); if (S.phase !== "waiting") { onEnded(); } }, 1000); } }
  function stopTicker() { if (ticker) { clearInterval(ticker); ticker = null; } }
  // A countdown that ran out: stop polling and forget the secret.
  function onEnded() { if (S.phase === "failed") { run++; forget(); } }
  // Forget the phone request; its key goes too unless the token is now bound to it.
  async function forget() {
    var t = sess && sess.thumbprint;
    sess = null; challenge = null;
    await C.sessionRemove("phoneSignin");
    if (t && (await C.load()).thumbprint !== t) { try { await KS.remove(t); } catch (e) { /* pruned later */ } }
  }

  async function emailRecovery() {
    if (!sess || !challenge) { return; }
    $("lost-send").disabled = true;
    try {
      await C.phoneEmailRecovery(sess.server, challenge);
      $("lost-sent").hidden = false;
    } catch (e) {
      var msg = e && (e.status === 401) ? "This sign-in step expired. Start again." :
        e && (e.status === 429) ? "Too many recovery emails requested. Try again later, or use a recovery code." :
        "Could not request a recovery link. Start again.";
      dispatch({ type: "codeRejected", message: msg });
    } finally { $("lost-send").disabled = false; }
  }

  function label() { return C.defaultLabel(navigator.userAgent); }

  // "Sign in with your account": the server's own sign-in page in a browser window, then a token bound to a new key.
  async function oauth() {
    var server = C.normaliseServer($("server").value);
    if (!server) { dispatch({ type: "startFailed", message: "Enter the server address, for example sms.example.com." }); return; }
    if (!C.hostAllowedForSignin(server)) {
      dispatch({ type: "startFailed", message: "Account sign-in needs an https server (plain http is only allowed for this computer or a private network). Use an API token instead." }); return;
    }
    dispatch({ type: "oauthStart" });
    try {
      // First await in the click handler, so the browser still sees the user gesture.
      if (!(await C.requestAccess(server))) { dispatch({ type: "oauthFailed", message: "Access to the server was not granted." }); return; }
      await C.oauthSignIn(server, { label: label(), onAuthorized: function () { dispatch({ type: "oauthAuthorized" }); } });
      dispatch({ type: "completed" });
      setTimeout(closeTab, 2500);
    } catch (e) { dispatch({ type: "oauthFailed", message: e && e.message ? e.message : M.MESSAGES.unknown }); }
  }

  async function submit() {
    var server = C.normaliseServer($("server").value), ident = $("identifier").value.trim();
    if (!server || !ident) { dispatch({ type: "startFailed", message: "Enter the server and your email or mobile number." }); return; }
    if (!C.hostAllowedForSignin(server)) {
      dispatch({ type: "startFailed", message: "Phone sign-in needs an https server (plain http is only allowed for this computer or a private network). Use an API token instead." }); return;
    }
    dispatch({ type: "start" });
    var key = null;
    try {
      // First await in the click handler, so the browser still sees the user gesture.
      if (!(await C.requestAccess(server))) { dispatch({ type: "startFailed", message: "Access to the server was not granted." }); return; }
      var methods = await C.phoneMethods(server);
      if (!methods || !methods.phone) { dispatch({ type: "startFailed", message: "This server does not offer phone sign-in. Use an API token." }); return; }
      // the token will be bound to a new key (servers require it for the extension, spec 2026-12-26 section 6.2)
      try { key = await KS.newKey(); } catch (e) {
        dispatch({ type: "startFailed", message: "This browser cannot keep a private key for the extension (site data may be blocked). Use an API token." }); return;
      }
      var d = await C.phoneStart(server, ident, label(), key.publicRaw);
      sess = { server: server, id: d.request_id, secret: d.poll_secret, number: d.number_to_match, expiresAt: Date.now() + d.expires_in * 1000, interval: d.poll_interval_ms || 2000, thumbprint: key.thumbprint };
      await C.sessionSet("phoneSignin", sess);
      var prev = await C.load();
      if (prev.server && prev.server !== server) { await C.clearToken(); }      // never keep server A's token against server B
      api.storage.local.set({ server: server });
      dispatch({ type: "started", number: d.number_to_match, expires_in: d.expires_in });
      poll();
    } catch (e) {
      if (key && !sess) { try { await KS.remove(key.thumbprint); } catch (x) { /* pruned later */ } }
      dispatch({ type: "startFailed", message: e && e.message ? e.message : M.MESSAGES.unknown });
    }
  }

  async function poll() {
    var my = ++run, s = sess;
    try {
      var d = await C.phonePoll(s.server, s.id, s.secret, { intervalMs: s.interval, shouldStop: function () { return my !== run; } });
      if (my !== run) { return; }
      var ev = M.statusEvent(d.status);
      if (ev.type === "failed") { await forget(); dispatch(ev); return; }
      if (d.status === "completed") { await forget(); dispatch({ type: "failed", reason: "unknown" }); return; }
      dispatch({ type: "approved" });
      await finish({});
    } catch (e) {
      if (my !== run) { return; }
      await forget();
      dispatch({ type: "failed", reason: e && e.kind === "network" ? "network" : "expired", message: e && e.status === 404 ? undefined : (e && e.kind === "network" ? M.MESSAGES.network : undefined) });
    }
  }

  async function finish(extra) {
    if (saving || !sess) { return; }
    saving = true;
    try {
      var cfg = await C.load();
      if (cfg.token && cfg.server === sess.server && !extra.replaces_token) { extra = Object.assign({ replaces_token: cfg.token }, extra); }
      var d = await C.phoneComplete(sess.server, sess.id, sess.secret, extra, sess.thumbprint);
      if (d.totp_required) {
        // the half-login challenge for "Lost your authenticator?" (memory only; a reload asks complete again and gets a fresh one)
        challenge = typeof d.challenge === "string" ? d.challenge : null;
        $("lost-sent").hidden = true;
        dispatch({ type: "totpRequired", emailRecovery: !!d.email_recovery }); return;
      }
      await forget(); dispatch({ type: "completed" });
      setTimeout(closeTab, 2500);
    } catch (e) {
      if (S.phase === "code" && e && e.status === 401) { dispatch({ type: "codeRejected", message: e.message }); return; }
      await forget(); run++;
      dispatch({ type: "failed", reason: e && e.status === 410 ? "expired" : "unknown", message: e && e.status !== 410 ? e.message : undefined });
    } finally { saving = false; }
  }

  async function cancel() {
    var s = sess; run++; dispatch({ type: "cancel" });
    await forget();
    if (s) { try { await C.phoneCancel(s.server, s.id, s.secret); } catch (e) { /* the request expires on its own */ } }
  }

  async function resend() {
    if (!M.canResend(S) || !sess) { return; }
    try { var d = await C.phoneResend(sess.server, sess.id, sess.secret); dispatch({ type: "resendOk", resend_in: d.resend_in }); }
    catch (e) { dispatch({ type: "resendOk", resend_in: e && e.retryAfter ? e.retryAfter : M.RESEND_COOLDOWN }); }
  }

  function closeTab() { try { api.tabs.getCurrent(function (t) { if (t && t.id != null) { api.tabs.remove(t.id); } else { window.close(); } }); } catch (e) { window.close(); } }

  $("view-form").onsubmit = function (e) { e.preventDefault(); if (!M.isBusy(S)) { submit(); } };
  $("oauth").onclick = function () { if (!M.isBusy(S)) { oauth(); } };
  $("view-code").onsubmit = function (e) {
    e.preventDefault();
    var v = $("code").value.trim();
    if (!v) { dispatch({ type: "codeRejected", message: "Enter the code." }); return; }
    finish($("use-recovery").checked ? { recovery_code: v } : { code: v });
  };
  $("use-recovery").onchange = render;
  $("lost-send").onclick = emailRecovery;
  $("cancel").onclick = cancel; $("code-cancel").onclick = cancel; $("resend").onclick = resend;
  $("restart").onclick = function () { dispatch({ type: "reset" }); };
  $("close").onclick = closeTab;

  async function boot() {
    var cfg = await C.load();
    $("server").value = cfg.server || "";
    render();
    var saved = await C.sessionGet("phoneSignin"), left = saved ? Math.ceil((saved.expiresAt - Date.now()) / 1000) : 0;
    if (saved && left > 0) {
      sess = saved; $("server").value = saved.server;
      dispatch({ type: "resume", number: saved.number, remaining: left, resend_in: 0 });
      poll();
    } else if (saved) { sess = saved; await forget(); }
    // keys left by abandoned sign-ins (older than 10 minutes, so another tab's sign-in in progress keeps its key)
    try { await KS.prune([(await C.load()).thumbprint, sess && sess.thumbprint], 600000); } catch (e) { /* no key storage */ }
  }
  boot();
})();
