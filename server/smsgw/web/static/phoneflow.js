// Phone-approved sign-in (docs/superpowers/specs/2026-12-25-phone-auth-design.md §4.1), DOM-free so it runs under node
// (tests/web/js/phoneflow.test.js). The DOM glue is phonelogin.js.
//   env.api(method, path, body, headers) -> Promise<{status, ok, data, headers?}>
//   env.timers: { set(fn, ms) -> id, clear(id), now() -> ms }
//   env.ui: waiting(number), tick({left, resendIn, text, resendText}), announce(msg), outcome(kind, msg), totp(emailOffered),
//           totpSent(), flash(msg), done(data), busy(bool), backToForm()
// The poll secret lives only in this closure: it travels in the X-Login-Secret header, never in a URL.
(function (root) {
  "use strict";
  var BACKOFF = [2000, 4000, 8000, 10000];
  var MSG = {
    denied: "The sign-in was refused on your phone.",
    expired: "The request expired. Start again.",
    superseded: "A newer sign-in request replaced this one.",
    cancelled: "The sign-in request was cancelled.",
    failed: "Sign-in could not be completed. Start again."
  };

  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  // 107 -> "1:47"; negative -> "0:00"
  function fmtClock(seconds) {
    var s = Math.max(0, Math.ceil(seconds));
    return Math.floor(s / 60) + ":" + pad2(s % 60);
  }
  function minutesText(retryAfterS) {
    var m = Math.max(1, Math.ceil((retryAfterS || 60) / 60));
    return m + (m === 1 ? " minute" : " minutes");
  }
  function tooMany(retryAfterS) {
    return "Too many attempts. Try again in " + minutesText(retryAfterS) + ", or use the Password tab.";
  }
  // The number as shown and announced: "47" and "Number to match: 47"
  function numberView(n) {
    var v = (typeof n === "number" && n >= 10 && n <= 99) ? String(n) : "--";
    return { text: v, label: "Number to match: " + v };
  }

  // Tablist keyboard model (roving tabindex): Left/Right wrap, Home/End jump, anything else is not ours (null).
  function tabKey(key, index, count) {
    if (count < 1 || index < 0 || index >= count) { return null; }
    if (key === "ArrowRight") { return (index + 1) % count; }
    if (key === "ArrowLeft") { return (index + count - 1) % count; }
    if (key === "Home") { return 0; }
    if (key === "End") { return count - 1; }
    return null;
  }
  // Which tab starts selected: Phone when the server offers it, else there are no tabs at all.
  function tabsModel(phoneEnabled, selected) {
    if (!phoneEnabled) { return null; }
    var sel = selected === "password" ? "password" : "phone";
    return ["phone", "password"].map(function (id) {
      var on = id === sel;
      return { id: id, label: id === "phone" ? "Phone" : "Password", selected: on, tabindex: on ? 0 : -1, panelHidden: !on };
    });
  }

  function create(env) {
    var ui = env.ui, T = env.timers;
    var st = null;          // {rid, secret, deadline, resendAt, pollTimer, tickTimer, failures, announced30, done}

    function stopTimers() {
      if (!st) { return; }
      if (st.pollTimer !== null) { T.clear(st.pollTimer); st.pollTimer = null; }
      if (st.tickTimer !== null) { T.clear(st.tickTimer); st.tickTimer = null; }
    }
    function finish(kind, msg) {
      stopTimers();
      if (st) { st.done = true; }
      ui.announce(msg);
      ui.outcome(kind, msg);
    }
    function hdr() { return { "X-Login-Secret": st.secret }; }
    function path(what) { return "/api/v1/auth/phone/" + encodeURIComponent(st.rid) + "/" + what; }

    function tick() {
      if (!st || st.done) { return; }
      var now = T.now(), left = (st.deadline - now) / 1000, resendIn = Math.max(0, Math.ceil((st.resendAt - now) / 1000));
      ui.tick({ left: Math.max(0, Math.ceil(left)), resendIn: resendIn, text: "Expires in " + fmtClock(left),
                resendText: resendIn > 0 ? "Resend in " + resendIn + " s" : "" });
      if (!st.announced30 && left <= 30 && left > 0) { st.announced30 = true; ui.announce("30 seconds left"); }
      if (left <= 0) { return finish("expired", MSG.expired); }
      st.tickTimer = T.set(tick, 1000);
    }

    function schedulePoll(ms) {
      if (!st || st.done) { return; }
      st.pollTimer = T.set(poll, ms);
    }

    function onStatus(d) {
      if (d.status === "approved") { return complete({}); }
      if (d.status === "awaiting_code") { return complete({}); }
      if (d.status === "pending") {
        if (typeof d.expires_in === "number") { st.deadline = T.now() + d.expires_in * 1000; }
        return schedulePoll(st.interval);
      }
      if (d.status === "completed") { return finish("expired", MSG.failed); }
      return finish(MSG[d.status] ? d.status : "expired", MSG[d.status] || MSG.expired);
    }

    function poll() {
      if (!st || st.done) { return Promise.resolve(); }
      st.pollTimer = null;
      var mine = st;
      return Promise.resolve(env.api("GET", path("status"), undefined, hdr())).then(function (res) {
        if (st !== mine || st.done) { return; }
        if (res.ok && res.data) { st.failures = 0; return onStatus(res.data); }
        if (res.status === 404) { return finish("expired", MSG.expired); }
        // network error / 5xx / 429: back off 2, 4, 8, 10 s until the request expires
        var wait = BACKOFF[Math.min(st.failures, BACKOFF.length - 1)];
        st.failures += 1;
        return schedulePoll(wait);
      });
    }

    function start(identifier, client) {
      var v = String(identifier || "").trim();
      if (!v) { ui.flash("Enter your email address or mobile number."); return Promise.resolve(); }
      cancelTimersOnly();
      ui.busy(true);
      return Promise.resolve(env.api("POST", "/api/v1/auth/phone/start", { identifier: v, client: client || "web" })).then(function (res) {
        ui.busy(false);
        if (res.ok && res.data && res.data.request_id) {
          var d = res.data, now = T.now();
          st = { rid: d.request_id, secret: d.poll_secret, deadline: now + d.expires_in * 1000, resendAt: now + 30000,
                 interval: d.poll_interval_ms || 2000, pollTimer: null, tickTimer: null, failures: 0, announced30: false,
                 done: false, number: d.number_to_match };
          ui.waiting(numberView(d.number_to_match));
          tick();
          schedulePoll(st.interval);
          return;
        }
        if (res.status === 429) { return ui.flash(tooMany(res.retryAfter)); }
        if (res.status === 422) { return ui.flash("Enter a valid email address or mobile number."); }
        if (res.status === 404) { return ui.flash("Phone sign-in is not available. Use the Password tab."); }
        return ui.flash("Could not start the sign-in. Try again, or use the Password tab.");
      });
    }

    function resend() {
      if (!st || st.done) { return Promise.resolve(); }
      return Promise.resolve(env.api("POST", path("resend"), undefined, hdr())).then(function (res) {
        if (res.ok) { st.resendAt = T.now() + ((res.data && res.data.resend_in) || 30) * 1000; ui.announce("Sent again to your phone."); return; }
        if (res.status === 429) { return ui.flash("You can resend again shortly."); }
        if (res.status === 409) { return poll(); }
        return ui.flash("Could not resend. Try again.");
      });
    }

    function cancelTimersOnly() { stopTimers(); if (st) { st.done = true; } }

    // Cancel (and "Use password instead"): tells the server, whatever it answers the page moves on.
    function cancel() {
      if (!st) { return Promise.resolve(); }
      var mine = st;
      cancelTimersOnly();
      return Promise.resolve(env.api("POST", "/api/v1/auth/phone/" + encodeURIComponent(mine.rid) + "/cancel", undefined,
                                     { "X-Login-Secret": mine.secret })).then(function () {
        ui.backToForm();
      });
    }

    function complete(body) {
      stopTimers();
      var mine = st;
      return Promise.resolve(env.api("POST", path("complete"), body || {}, hdr())).then(function (res) {
        if (st !== mine) { return; }
        if (res.ok && res.data && res.data.totp_required) {
          st.done = true;
          st.challenge = res.data.challenge || null;
          return ui.totp(res.data.email_recovery === true);
        }
        if (res.ok && res.data) { st.done = true; ui.announce("Signed in."); return ui.done(res.data); }
        if (res.status === 401) { return ui.flash("Code not accepted. Try again."); }
        if (res.status === 410) { return finish("expired", MSG.expired); }
        if (res.status === 429) { return ui.flash(tooMany(res.retryAfter)); }
        return finish("expired", MSG.failed);
      });
    }

    function submitCode(value, isRecovery) {
      var v = String(value || "").trim();
      if (!st || !v) { return Promise.resolve(); }
      var body = isRecovery ? { recovery_code: v } : { code: v.replace(/\s+/g, "") };
      return complete(body);
    }

    function requestEmailRecovery() {
      if (!st || !st.challenge) { return Promise.resolve(); }
      return Promise.resolve(env.api("POST", "/api/v1/auth/login/totp/email-recovery", { challenge: st.challenge })).then(function (res) {
        if (res.ok) { return ui.totpSent(); }
        if (res.status === 429) { return ui.flash("Too many recovery emails requested. Try again later, or use a recovery code."); }
        return ui.flash("Could not request a recovery link. Start again.");
      });
    }

    function state() { return st ? { rid: st.rid, done: st.done, deadline: st.deadline } : null; }

    return { start: start, poll: poll, resend: resend, cancel: cancel, submitCode: submitCode,
             requestEmailRecovery: requestEmailRecovery, state: state };
  }

  var api = { create: create, fmtClock: fmtClock, numberView: numberView, tabKey: tabKey, tabsModel: tabsModel,
              tooMany: tooMany, MSG: MSG, BACKOFF: BACKOFF };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGPhoneFlow = api; }
})(this);
