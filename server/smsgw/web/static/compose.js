// Compose box: device + SIM pickers (defaults from account/device), posts /api/v1/messages.
(function () {
  "use strict";
  var SG = window.SG, devices = [], deviceTouched = false;
  var TERMINAL = { delivered: 1, failed: 1, expired: 1, unknown: 1 };

  function simLabel(s) {
    return SG.clean((s.label || "SIM " + s.subscription_id) + (s.number ? " (" + s.number + ")" : ""));
  }

  function fillSims() {
    var dev = devices.filter(function (d) { return d.id === document.getElementById("device").value; })[0];
    var sel = SG.clear(document.getElementById("sim"));
    sel.appendChild(SG.el("option", { value: "", text: "Phone default" }));
    if (!dev) { return; }
    dev.sims.forEach(function (s) {
      sel.appendChild(SG.el("option", { value: String(s.subscription_id), text: simLabel(s) }));
    });
    var pick = dev.default_sim;
    if (pick === null || pick === undefined) {
      var d = dev.sims.filter(function (s) { return s.is_default; })[0];
      pick = d ? d.subscription_id : null;
    }
    if (pick !== null && pick !== undefined) { sel.value = String(pick); }
  }

  var Guard = window.SGComposeGuard, Adv = window.SGComposeAdv;

  function selectedDeviceId() { var el = document.getElementById("device"); return el ? el.value : ""; }

  // Disables Send (aria-disabled + the explanation, linked by aria-describedby) while the chosen phone cannot send.
  function applyGuard() {
    var g = Guard.evaluate(devices, selectedDeviceId());
    var btn = document.getElementById("send-btn"), box = document.getElementById("send-guard");
    document.getElementById("send-guard-text").textContent = g.text;
    box.hidden = g.canSend;
    if (g.canSend) { btn.removeAttribute("aria-disabled"); btn.removeAttribute("aria-describedby"); }
    else { btn.setAttribute("aria-disabled", "true"); btn.setAttribute("aria-describedby", "send-guard-text"); }
    return g;
  }

  // Task 52: the "Sending from <phone>" hint (only when the default phone is unavailable) and the summary of the user's changes sit
  // outside the collapsed Advanced settings region, so the choice in effect is never hidden.
  function paintAdvanced() {
    var h = Adv.hint(devices, selectedDeviceId());
    document.getElementById("adv-hint-text").textContent = SG.clean(h.text);
    document.getElementById("adv-hint").hidden = !h.show;
    var simSel = document.getElementById("sim"), opt = simSel.options[simSel.selectedIndex];
    var s = Adv.summary(devices, selectedDeviceId(), simSel.value, opt ? opt.textContent : "Phone default");
    var el = document.getElementById("adv-summary");
    el.textContent = s.show ? SG.clean(s.text) : "";
    el.hidden = !s.show;
    document.getElementById("adv-btn").classList.toggle("has-changes", s.show);
  }

  function renderDevices(keep) {
    var sel = SG.clear(document.getElementById("device"));
    if (!devices.length) { sel.appendChild(SG.el("option", { value: "", text: "No devices paired" })); }
    devices.forEach(function (d) {
      sel.appendChild(SG.el("option", { value: d.id, text: SG.clean(d.name) + " (" + d.status + ")" }));
    });
    var kept = keep && devices.filter(function (d) { return d.id === keep.device; })[0];
    if (devices.length) { sel.value = Adv.pickDevice(devices, kept ? kept.id : "", deviceTouched); }
    fillSims();
    if (kept && kept.id === sel.value && keep.sim !== "" && Array.prototype.some.call(document.getElementById("sim").options, function (o) { return o.value === keep.sim; })) {
      document.getElementById("sim").value = keep.sim;
    }
    applyGuard();
    paintAdvanced();
  }

  // keep=true (a refresh): the user's device and SIM choice survives the rebuild.
  function loadDevices(keep) {
    var before = keep ? { device: selectedDeviceId(), sim: document.getElementById("sim").value } : null;
    return SG.api("GET", "/api/v1/devices").then(function (res) {
      if (!res.ok) { return; }                 // keep the last known state on a network blip
      devices = (res.data && res.data.devices) || [];
      renderDevices(before);
    });
  }

  // opts.number: fixed recipient (thread view; a function when the thread can change, Task 54) | opts.recipients: the recipient field (home); opts.onDevices(devices): after the
  // device list loaded; opts.onJob(job, text): called per queued job.
  function mount(opts) {
    var form = document.getElementById("compose");
    document.getElementById("device").addEventListener("change", function () { deviceTouched = true; fillSims(); applyGuard(); paintAdvanced(); });
    document.getElementById("sim").addEventListener("change", paintAdvanced);
    // "Change" next to the hint opens the Advanced settings popup (focus moves to the Device picker).
    document.getElementById("adv-change").addEventListener("click", function (ev) { ev.preventDefault(); window.SGPopover.open("adv-btn"); });
    loadDevices().then(function () { if (opts.onDevices) { opts.onDevices(devices); } });
    // Live: every 30 s while visible, on focus, and (when Task 48's stream is present) on device events.
    function refresh() { loadDevices(true).then(function () { if (opts.onDevices) { opts.onDevices(devices); } }); }
    SG.poll(refresh, 30000);
    window.addEventListener("focus", refresh);
    try {
      var bus = SG.live || SG.events;           // Task 48's stream (SG.live); optional, the polls above keep working without it
      if (bus && typeof bus.on === "function") {
        var later = SG.live && SG.live.debounce ? SG.live.debounce(refresh, 250) : refresh;
        ["device.updated", "device.removed", "device.paired", "device.offline", "device.unregistered"].forEach(function (n) { bus.on(n, later); });
      }
    } catch (e) { /* the stream is optional */ }
    // Task 62: Ctrl+Enter / Cmd+Enter in the message box presses Send (same validation and guard); plain Enter stays a newline.
    var inflight = false, K = window.SGSendKey, sendBtn = document.getElementById("send-btn");
    if (K) {
      var tip = K.hint(navigator.platform);
      sendBtn.title = tip; sendBtn.setAttribute("data-tip", tip); sendBtn.setAttribute("aria-keyshortcuts", "Control+Enter Meta+Enter");
      document.getElementById("text").addEventListener("keydown", function (ev) {
        if (!K.isSendChord(ev)) { return; }
        ev.preventDefault();
        if (sendBtn.disabled || sendBtn.getAttribute("aria-busy") === "true" || sendBtn.getAttribute("aria-disabled") === "true") { return; }
        if (form.requestSubmit) { form.requestSubmit(sendBtn); } else { sendBtn.click(); }
      });
    }
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (!applyGuard().canSend) { return; }
      // thread view: a fixed number. Home: the recipient field (chips; commits what is typed, or shows its own message).
      var to = (typeof opts.number === "function" ? opts.number() : opts.number) || (opts.recipients && opts.recipients.recipients());
      if (!to) { return; }
      var text = document.getElementById("text").value;
      var dev = document.getElementById("device").value, sim = document.getElementById("sim").value;
      var body = { to: to, text: text, device_id: dev || null, sim: sim === "" ? null : parseInt(sim, 10) };
      if (inflight) { return; }                // Task 62: one send at a time (a second Ctrl+Enter or click waits for the answer)
      // MMS (mms.js): opts.extra() adds {attachments, subject}, or returns false to hold the send (it says why)
      var extra = opts.extra ? opts.extra(to) : null;
      if (extra === false) { return; }
      Object.keys(extra || {}).forEach(function (k) { body[k] = extra[k]; });
      inflight = true;
      SG.api("POST", "/api/v1/messages", body).then(function (res) {
        inflight = false;
        if (!res.ok) {
          var code = res.data && res.data.error;
          var mmsText = opts.errorText && opts.errorText(code, res.data && res.data.detail);
          if (mmsText) { loadDevices(true); return SG.flash("Not sent: " + mmsText); }
          if (opts.recipients && code === "bad_number") {
            return opts.recipients.showError("A recipient number was not accepted by the server. Check each number, including the country code.");
          }
          if (opts.recipients && code === "too_many_recipients") { return opts.recipients.showError("Too many recipients: send to at most 20 at once."); }
          if (Guard.refusalText(code)) { loadDevices(true); return SG.flash("Not sent: " + Guard.refusalText(code)); }
          return SG.flash("Send failed: " + SG.errorText(res));
        }
        SG.flash("", "ok");
        // L5 + H1: clear the box only if it still holds what was sent and still belongs to the conversation it was sent to
        var box = document.getElementById("text"), same = typeof opts.number !== "function" || opts.number() === to;
        if (same && box.value === text) { box.value = ""; }
        if (opts.onSent) { opts.onSent(res.data.jobs || []); }
        (res.data.jobs || []).forEach(function (j) { opts.onJob(j, text); });
      });
    });
  }

  // Tracks a job until it reaches a terminal state; cb(state) on every change. Returns stop(). Task 48: the live event job.updated
  // (ids and state only) triggers an immediate re-fetch through the API; the poll stays as a slower fallback.
  function track(job, cb) {
    var state = job.state, off = function () {};
    function check() {
      if (TERMINAL[state]) { stop(); return; }
      SG.api("GET", "/api/v1/messages/" + encodeURIComponent(job.id)).then(function (res) {
        if (res.ok && res.data.state !== state) {
          state = res.data.state;
          cb(state, res.data);
          if (TERMINAL[state]) { stop(); }
        }
      });
    }
    var stopPoll = SG.poll(check, SG.live ? 15000 : 5000);
    function stop() { stopPoll(); off(); }
    if (SG.live) { off = SG.live.on("job.updated", function (d) { if (d.job_id === job.id && d.state !== state) { check(); } }); }
    if (TERMINAL[state]) { stop(); }
    return stop;
  }

  // The phone and SIM the form would send from (mms.js sizes attachments against that SIM's carrier limit).
  function current() {
    var id = selectedDeviceId(), sim = document.getElementById("sim");
    return { device: devices.filter(function (d) { return d.id === id; })[0] || null, sim: sim ? sim.value : "" };
  }

  window.SGCompose = { mount: mount, track: track, current: current };
})();
