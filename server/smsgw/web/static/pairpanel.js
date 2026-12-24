// Pairing panel glue (Task 48): markup from templates/_pair_panel.html (ids <prefix>-*), logic from SGPairModel.
// open() issues a one-time code, draws the compact QR (only https://<host>/pair#code=<CODE>) and shows the server address and the
// code with copy buttons and a countdown. The live event device.paired for THIS code (matched by pairing_id) turns the panel into
// a green "Paired successfully: <name>" status (role=status, aria-live=polite); pairing.expired (or the countdown) expires it.
// Focus only moves when it was inside the part that disappears.
// Task 50: success must not depend on the live stream getting through every proxy: while the code is pending the panel ALSO polls
// GET /api/v1/pairing/<pairing_id> every 3 s (SGPairModel.watch); whichever signal arrives first wins, success is shown once, and
// the poll stops on success, expiry, a new code or close. The "Server host" row shows host[:port] only (what the app's Server
// host field takes); the QR keeps the full pair URL.
(function () {
  "use strict";
  var SG = window.SG, M = window.SGPairModel;

  // opts: {onPaired(data), onClose()}
  function mount(prefix, opts) {
    opts = opts || {};
    var $ = function (s) { return document.getElementById(prefix + "-" + s); };
    var panel = $("panel");
    if (!panel) { return null; }
    var qrBox = $("qr"), pending = $("pending"), status = $("status"), renew = $("renew"), closeBtn = $("close");
    var codeEl = $("code"), serverEl = $("server"), cd = $("countdown");
    var cur = null, timer = null, subscribed = false, seq = 0, watcher = null;

    function stopTimer() { if (timer !== null) { clearInterval(timer); timer = null; } }
    function stopWatch() { if (watcher) { watcher.stop(); watcher = null; } }
    function setStatus(text, kind) { status.textContent = text || ""; status.className = "status-line pair-status" + (kind ? " " + kind : ""); }
    function focusInside(node) { var a = document.activeElement; return !!(a && node.contains(a)); }

    function expire() {
      stopTimer();
      stopWatch();
      var refocus = focusInside(pending);
      cd.textContent = "This code has expired.";
      codeEl.textContent = "expired";
      SG.clear(qrBox);
      if (cur) { cur.expired = true; }
      renew.hidden = false;
      if (refocus) { renew.focus(); }
    }
    function tick() {
      if (!cur || cur.expired) { return; }
      var c = M.countdown(cur.expires, Date.now() / 1000);
      cd.textContent = c.text;
      if (c.expired) { expire(); }
    }
    function showPaired(data) {
      if (!cur) { return; }
      var refocus = focusInside(pending);
      stopTimer();
      watcher = null;
      cur = null;
      SG.clear(qrBox);
      pending.hidden = true;
      setStatus(M.successText(data, SG.clean), "ok");
      renew.hidden = false;
      if (refocus) { status.focus(); }
      leaveLater();
      if (opts.onPaired) { opts.onPaired(data); }
    }
    // After a success the panel goes away by itself: it lingers M.SUCCESS_LINGER_MS (30 s), fades out, then closes. Any new code,
    // a manual close or reopening cancels it.
    var leaveTimer = null, fadeTimer = null;
    function cancelLeave() {
      if (leaveTimer) { clearTimeout(leaveTimer); leaveTimer = null; }
      if (fadeTimer) { clearTimeout(fadeTimer); fadeTimer = null; }
      panel.classList.remove("is-leaving");
    }
    function leaveLater() {
      cancelLeave();
      leaveTimer = setTimeout(function () {
        leaveTimer = null;
        var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (calm) { close(); return; }
        panel.classList.add("is-leaving");
        fadeTimer = setTimeout(function () { fadeTimer = null; close(); }, M.SUCCESS_FADE_MS);
      }, M.SUCCESS_LINGER_MS);
    }
    // live events: handed to the watcher of the code on show (it ignores other codes and anything after the first signal)
    function onPaired(data) { if (watcher) { watcher.paired(data); } }
    function onExpired(data) { if (watcher && cur && !cur.expired) { watcher.expired(data); } }
    function startWatch(pairingId) {
      stopWatch();
      watcher = M.watch({
        pairingId: pairingId,
        fetch: function (id) { return SG.quietApi("GET", "/api/v1/pairing/" + encodeURIComponent(id)); },
        onPaired: showPaired,
        onExpired: function () { if (cur && !cur.expired) { expire(); } }
      });
    }
    function subscribe() {
      if (subscribed || !SG.live) { return; }
      subscribed = true;
      SG.live.on("device.paired", onPaired);
      SG.live.on("pairing.expired", onExpired);
    }

    function issue() {
      cancelLeave();
      var my = ++seq;
      stopWatch();
      renew.hidden = true;
      setStatus("", "");
      pending.hidden = false;
      cd.textContent = "";
      return SG.api("POST", "/api/v1/devices/pair", {}).then(function (res) {
        if (my !== seq) { return; }
        if (!res.ok) { renew.hidden = false; SG.flash("Could not create a pairing code: " + SG.errorText(res)); return; }
        var d = res.data;
        cur = { pairing_id: d.pairing_id, expires: d.expires, code: d.code, server: M.hostOf(d.server_url || window.location.origin), expired: false };
        codeEl.textContent = d.code;
        serverEl.textContent = cur.server;
        try { window.SGQr.draw(qrBox, M.qrText(d)); } catch (e) { SG.flash("QR rendering failed; use the server address and the one-time code."); }
        stopTimer();
        timer = setInterval(tick, 1000);
        tick();
        if (d.pairing_id) { startWatch(d.pairing_id); }
      });
    }

    renew.addEventListener("click", function () { cancelLeave(); issue(); });
    $("copy-server").addEventListener("click", function (ev) { if (cur) { SG.copyText(cur.server, ev.currentTarget); } });
    $("copy-code").addEventListener("click", function (ev) { if (cur && !cur.expired) { SG.copyText(cur.code, ev.currentTarget); } });

    function close() {
      cancelLeave();
      seq++;
      stopTimer();
      stopWatch();
      cur = null;
      SG.clear(qrBox);
      panel.hidden = true;
      if (opts.onClose) { opts.onClose(); }
    }
    if (closeBtn) { closeBtn.addEventListener("click", close); }
    panel.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && closeBtn && !panel.hidden) { close(); } });

    return {
      open: function () { subscribe(); panel.hidden = false; return issue(); },
      close: close,
      isOpen: function () { return !panel.hidden; },
      pendingId: function () { return cur ? cur.pairing_id : null; }
    };
  }

  window.SGPairPanel = { mount: mount };
})();
