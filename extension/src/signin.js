// The sign-in tab: Sign in with your phone (spec 2026-12-26 section 9.2), the only way the extension signs in. The server
// address (https only, remembered after sign out) and an email or mobile number; host access for that server; a new
// browser-bound key and a PKCE verifier; POST /oauth/phone/start; the matching number with a countdown, Resend and Cancel while
// status is polled; the authenticator code when the server asks for it; complete gives an authorization code that is redeemed
// at POST /oauth/token (redirect_uri urn:smsgw:phone, the verifier, the public key and the key proof).
// The request id, poll secret and verifier live only in storage.session ("phoneSignin") and are wiped on completion, cancel
// and expiry. All state transitions live in signinmodel.js, the requests in client.js, the server's shapes in phoneoauth.js.
(function () {
  "use strict";
  var api = window.browser || window.chrome, C = window.SGClient, M = window.SGSigninModel, KS = window.SGKeystore, O = window.SGOAuth;
  var $ = function (id) { return document.getElementById(id); };
  var SESSION_KEY = "phoneSignin";
  var S = M.initial({}), sess = null, run = 0, ticker = null, saving = false, challenge = null, lastFocus = null;
  var TITLES = { form: "Sign in", starting: "Sign in with your phone", waiting: "Approve on your phone", completing: "Signing in",
    code: "Enter your code", failed: "Sign-in not completed", done: "Signed in" };
  var FOCUS = { server: "server", identifier: "identifier", start: "start", title: "title", code: "code", restart: "restart", close: "close" };

  function dispatch(ev) { S = M.reduce(S, ev); render(); }
  function busyAttr(el, on) { if (on) { el.setAttribute("aria-busy", "true"); } else { el.removeAttribute("aria-busy"); } }

  function render() {
    var p = S.phase, busy = M.isBusy(S);
    var showCode = p === "code" || (p === "completing" && S.codeStep);
    $("view-form").hidden = !(p === "form" || p === "starting");
    $("view-wait").hidden = !(p === "waiting" || (p === "completing" && !S.codeStep));
    $("view-code").hidden = !showCode;
    $("view-failed").hidden = p !== "failed";
    $("view-done").hidden = p !== "done";
    $("start").disabled = p !== "form"; $("server").readOnly = p !== "form"; $("identifier").readOnly = p !== "form";
    busyAttr($("start"), p === "starting");
    busyAttr($("main"), busy);
    if ($("server").value !== S.server) { $("server").value = S.server; }
    if ($("identifier").value !== S.identifier) { $("identifier").value = S.identifier; }
    $("title").textContent = TITLES[p];
    var m = $("msg");
    m.textContent = p === "done" ? "Signed in. This browser is now tied to your account. You can close this tab." : (p === "code" && S.codeError ? S.codeError : S.message);
    m.hidden = !m.textContent;
    m.className = p === "done" ? "ok" : (p === "failed" || (p === "form" && S.message) || (p === "code" && S.codeError) ? "err" : "");
    if (p === "waiting" || p === "completing") {
      if ($("number").textContent !== String(S.number)) { $("number").textContent = S.number == null ? "" : S.number; }
      $("countdown").textContent = M.clock(S.remaining);
      var r = $("resend");
      r.disabled = !M.canResend(S); busyAttr(r, !!S.resending);
      r.textContent = S.resendIn > 0 && p === "waiting" ? "Resend (" + S.resendIn + " s)" : "Resend";
    }
    $("code").disabled = p !== "code"; $("use-recovery").disabled = p !== "code"; $("code-submit").disabled = p !== "code";
    busyAttr($("code-submit"), showCode && p === "completing");
    $("lost").hidden = !(showCode && S.emailRecovery && challenge);
    $("code-label").textContent = $("use-recovery").checked ? "Recovery code" : "Authenticator code";
    if (p === "code" && S.codeError) { $("code").setAttribute("aria-invalid", "true"); } else { $("code").removeAttribute("aria-invalid"); }
    // Focus follows the step; a new message in the form or the code step (a refusal) brings the focus back to the field at fault.
    var f = p + ":" + S.focus + (p === "form" || p === "code" ? ":" + S.message + ":" + S.codeError : "");
    if (f !== lastFocus) { lastFocus = f; if (p !== "starting" && $(FOCUS[S.focus])) { $(FOCUS[S.focus]).focus(); } }
    if (p === "waiting") { startTicker(); } else { stopTicker(); }
  }
  function startTicker() {
    if (ticker) { return; }
    ticker = setInterval(function () { dispatch({ type: "tick" }); if (S.phase === "failed") { run++; forget(); } }, 1000);
  }
  function stopTicker() { if (ticker) { clearInterval(ticker); ticker = null; } }

  // Forget the phone request (secret, verifier, challenge); its key goes too unless the token is now bound to it.
  async function forget() {
    var t = sess && sess.thumbprint;
    sess = null; challenge = null;
    await C.sessionRemove(SESSION_KEY);
    if (t && (await C.load()).thumbprint !== t) { try { await KS.remove(t); } catch (e) { /* pruned later */ } }
  }

  function label() { return C.defaultLabel(navigator.userAgent); }

  async function submit() {
    if (S.phase !== "form") { return; }
    var typed = $("server").value, ident = $("identifier").value.trim();
    dispatch({ type: "edit", server: typed, identifier: $("identifier").value });
    var server = C.normaliseServer(typed), bad = C.serverProblem(server);
    if (bad) { dispatch({ type: "invalid", field: "server", message: bad }); return; }
    if (!ident) { dispatch({ type: "invalid", field: "identifier", message: "Enter your email address or mobile number." }); return; }
    dispatch({ type: "start" });
    var key = null;
    try {
      // First await in the click handler, so the browser still sees the user gesture.
      if (!(await C.requestAccess(server))) { dispatch({ type: "startFailed", field: "server", message: "Access to the server was not granted." }); return; }
      key = await C.newSignInKey();                       // a new key for every registration
      var verifier = O.newVerifier();
      var d = await C.phoneStart(server, { identifier: ident, challenge: await O.challengeFor(verifier), thumbprint: key.thumbprint, label: label() });
      sess = { server: server, identifier: ident, id: d.id, secret: d.secret, number: d.number, expiresAt: Date.now() + d.expiresIn * 1000,
        interval: d.intervalMs, thumbprint: key.thumbprint, verifier: verifier };
      await C.sessionSet(SESSION_KEY, sess);
      dispatch({ type: "started", number: d.number, expires_in: d.expiresIn });
      poll();
    } catch (e) {
      if (key && !sess) { try { await KS.remove(key.thumbprint); } catch (x) { /* pruned later */ } }
      dispatch({ type: "startFailed", field: e && e.code === "invalid_identifier" ? "identifier" : "start", message: e && e.message ? e.message : M.MESSAGES.unknown });
    }
  }

  async function poll() {
    var my = ++run, s = sess;
    try {
      var d = await C.phonePoll(s.server, s.id, s.secret, { intervalMs: s.interval, shouldStop: function () { return my !== run; },
        onStatus: function (x) { if (my === run && x.status === "pending") { dispatch(M.statusEvent("pending", x)); } } });
      if (my !== run) { return; }
      var ev = M.statusEvent(d.status, d);
      if (ev.type === "failed") { run++; await forget(); dispatch(ev); return; }
      dispatch({ type: "approved" });
      await finish({});
    } catch (e) {
      if (my !== run) { return; }
      run++; await forget();
      dispatch({ type: "failed", reason: e && e.kind === "network" ? "network" : "expired" });
    }
  }

  // complete (with the code when asked), then the token exchange. extra: {} | {code} | {recovery_code}.
  async function finish(extra) {
    if (saving || !sess) { return; }
    saving = true;
    var my = run, withCode = !!(extra.code || extra.recovery_code);
    try {
      var s = sess, r = await C.phoneComplete(s.server, s.id, s.secret, extra);
      if (my !== run) { return; }                         // cancelled meanwhile
      if (r.totp) {
        challenge = r.challenge;                          // memory only; a reload asks complete again and gets a fresh one
        $("lost-sent").hidden = true;
        dispatch({ type: "totpRequired", emailRecovery: r.emailRecovery }); return;
      }
      await C.redeemPhoneCode(s.server, r.code, s.verifier, s.thumbprint);
      await forget(); run++;
      dispatch({ type: "completed" });
      setTimeout(closeTab, 2500);
    } catch (e) {
      if (my !== run) { return; }
      if (withCode && e && e.status === 401) { dispatch({ type: "codeRejected", message: e.message }); return; }
      run++; await forget();
      dispatch({ type: "failed", reason: e && e.status === 410 ? "expired" : e && e.kind === "network" ? "network" : "unknown", message: e && e.status !== 410 ? e.message : undefined });
    } finally { saving = false; }
  }

  // Cancel forgets the request here; there is no cancel route for the extension, so it expires on the server on its own.
  async function cancel() {
    if (!M.isLive(S)) { return; }
    run++; dispatch({ type: "cancel" });
    await forget();
  }

  // Resend = a new start for the same identifier, key and verifier (the server supersedes the older request).
  async function resend() {
    if (!M.canResend(S) || !sess) { return; }
    var old = sess, my = ++run;                           // stops the old poll
    dispatch({ type: "resend" });
    try {
      var d = await C.phoneStart(old.server, { identifier: old.identifier, challenge: await O.challengeFor(old.verifier), thumbprint: old.thumbprint, label: label() });
      if (my !== run || sess !== old) { return; }
      sess = Object.assign({}, old, { id: d.id, secret: d.secret, number: d.number, expiresAt: Date.now() + d.expiresIn * 1000, interval: d.intervalMs });
      await C.sessionSet(SESSION_KEY, sess);
      dispatch({ type: "resent", number: d.number, expires_in: d.expiresIn });
    } catch (e) {
      if (my !== run || sess !== old) { return; }
      dispatch({ type: "resendFailed", resend_in: e && e.retryAfter ? e.retryAfter : M.RESEND_COOLDOWN, message: e && e.message });
    }
    poll();                                               // the new request, or the old one again
  }

  async function emailRecovery() {
    if (!sess || !challenge) { return; }
    var b = $("lost-send");
    b.disabled = true; busyAttr(b, true);
    try {
      await C.phoneEmailRecovery(sess.server, challenge);
      $("lost-sent").hidden = false;
    } catch (e) {
      var msg = e && e.status === 401 ? "This sign-in step expired. Start again." :
        e && e.status === 429 ? "Too many recovery emails requested. Try again later, or use a recovery code." :
        "Could not request a recovery link. Start again.";
      dispatch({ type: "codeRejected", message: msg });
    } finally { b.disabled = false; busyAttr(b, false); }
  }

  function closeTab() { try { api.tabs.getCurrent(function (t) { if (t && t.id != null) { api.tabs.remove(t.id); } else { window.close(); } }); } catch (e) { window.close(); } }

  $("view-form").onsubmit = function (e) { e.preventDefault(); submit(); };
  $("server").addEventListener("input", function () { dispatch({ type: "edit", server: $("server").value }); });
  $("identifier").addEventListener("input", function () { dispatch({ type: "edit", identifier: $("identifier").value }); });
  $("view-code").onsubmit = function (e) {
    e.preventDefault();
    if (S.phase !== "code") { return; }
    var v = $("code").value.trim();
    if (!v) { dispatch({ type: "codeRejected", message: "Enter the code." }); return; }
    var extra = $("use-recovery").checked ? { recovery_code: v } : { code: v };
    $("code").value = "";
    dispatch({ type: "codeSubmit" });
    finish(extra);
  };
  $("use-recovery").onchange = render;
  $("lost-send").onclick = emailRecovery;
  $("cancel").onclick = cancel; $("code-cancel").onclick = cancel; $("resend").onclick = resend;
  $("restart").onclick = function () { dispatch({ type: "reset" }); };
  $("close").onclick = closeTab;

  async function boot() {
    var cfg = await C.load();
    S = M.initial(cfg); render();       // the last server, remembered after sign out, prefills the field
    var saved = await C.sessionGet(SESSION_KEY), left = saved ? Math.ceil((saved.expiresAt - Date.now()) / 1000) : 0;
    if (saved && left > 0 && S.phase === "form") {
      // the tab was reloaded during a sign-in: pick the request up again
      sess = saved;
      dispatch({ type: "edit", server: saved.server, identifier: saved.identifier });
      dispatch({ type: "resume", number: saved.number, remaining: left, resend_in: 0 });
      poll();
    } else if (saved) { sess = saved; await forget(); }
    // keys left by abandoned sign-ins (older than 10 minutes, so another tab's sign-in in progress keeps its key)
    try { await KS.prune([(await C.load()).thumbprint, sess && sess.thumbprint], 600000); } catch (e) { /* no key storage */ }
  }
  boot();
})();
