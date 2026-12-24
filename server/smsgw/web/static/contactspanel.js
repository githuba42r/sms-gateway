// Contacts: shared page glue (Task 41). "Sync contacts" (ring the phone, then poll for the finished snapshot) and the in-page
// "Forget synced contacts" confirmation (same pattern as the Reset panels: tick "I understand", Cancel / Escape abort, no browser
// dialog; the state machine is SGFcmLogic.confirmStep). Contacts stay in page memory: nothing here touches web storage.
(function () {
  "use strict";
  var SG = window.SG, C = window.SGContacts, L = window.SGFcmLogic;

  function fetchSynced() {
    return SG.api("GET", "/api/v1/contacts?limit=1").then(function (res) { return (res.ok && res.data && res.data.synced) || {}; });
  }

  // opts: {device:{id,name}, button, note(text, kind), onFinished(synced), onBusy(bool)}. Resolves when the request was answered
  // (polling continues in the background up to 60 s).
  var running = {}, pollers = {};
  // Task 48: the live event contacts.synced for a device asks its running poller to check now instead of at the next 5 s tick
  // (the poll stays as the fallback when the stream is down).
  function nudge(deviceId) { var p = pollers[deviceId]; if (p && p.checkNow) { p.checkNow(); } }
  function syncDevice(opts) {
    var dev = opts.device;
    if (running[dev.id]) { return Promise.resolve(); }
    running[dev.id] = true;
    function done() { delete running[dev.id]; if (opts.button) { SG.setBusy(opts.button, false); } if (opts.onBusy) { opts.onBusy(false); } }
    if (opts.button) { SG.setBusy(opts.button, true, "Asking " + dev.name + " to sync contacts"); }
    if (opts.onBusy) { opts.onBusy(true); }
    return fetchSynced().then(function (before) {
      var baseline = (before[dev.id] && before[dev.id].last_complete_ts) || 0;
      return SG.api("POST", "/api/v1/devices/" + encodeURIComponent(dev.id) + "/contacts/sync", {}).then(function (res) {
        var ans = C.syncAnswer(res.status, SG.clean(dev.name));
        opts.note(ans.text, ans.kind);
        if (ans.kind !== "waiting") { done(); return; }
        var last = {};
        var poller = pollers[dev.id] = C.createPoller({
          check: function () { return fetchSynced().then(function (s) { last = s; return C.syncFinished(s, dev.id, baseline); }); },
          onDone: function () { delete pollers[dev.id]; done(); opts.note("Contacts synced from " + SG.clean(dev.name) + ".", "ok"); if (opts.onFinished) { opts.onFinished(last); } },
          onTimeout: function () {
            delete pollers[dev.id];
            done();
            opts.note(SG.clean(dev.name) + " has not finished syncing yet. It may be offline, or Contacts sync is off in the phone app (Settings → Contacts).", "error");
          }
        });
        poller.start();
      });
    });
  }

  // Forget panel. Markup comes from templates/_contacts_forget.html (ids <prefix>-reset-*). open(target): target =
  // {scope: "all devices" | "<device name>", request: {method, path}, onDone(deleted), restoreFocus: element}
  function mountForget(prefix) {
    var $ = function (s) { return document.getElementById(prefix + "-reset-" + s); };
    var panel = $("panel");
    if (!panel) { return null; }
    var ack = $("ack"), confirm = $("confirm"), cancel = $("cancel"), title = $("title"), scope = $("scope");
    var state = L.confirmInitial(), target = null;
    function paint() { panel.hidden = !state.open; ack.checked = state.ticked; confirm.disabled = !L.canConfirm(state); }
    function dispatch(ev) { state = L.confirmStep(state, ev); paint(); return state; }
    function close(focus) { dispatch({ type: "cancel" }); if (focus && target && target.restoreFocus) { target.restoreFocus.focus(); } }
    ack.addEventListener("change", function () { dispatch({ type: "tick", value: ack.checked }); });
    cancel.addEventListener("click", function () { close(true); });
    document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && state.open) { close(true); } });
    confirm.addEventListener("click", function () {
      if (!dispatch({ type: "confirm" }).fire || !target) { return; }
      var t = target;
      SG.setBusy(confirm, true, "Forgetting synced contacts");
      SG.api(t.request.method, t.request.path, { confirm: "forget" }).then(function (res) {
        SG.setBusy(confirm, false);
        if (!res.ok) { SG.flash("Could not forget the contacts: " + SG.errorText(res)); return; }
        SG.flash("", "ok");
        SG.announce("Synced contacts forgotten: " + res.data.deleted + " removed from the server.");
        if (t.onDone) { t.onDone(res.data.deleted); }
        if (t.restoreFocus) { t.restoreFocus.focus(); }
      });
    });
    paint();
    return {
      open: function (t) {
        target = t; title.textContent = "Forget synced contacts from " + t.scope + "?";
        scope.textContent = t.scope;
        dispatch({ type: "open" }); panel.focus();
      },
      close: function () { close(false); },
      isOpen: function () { return state.open; }
    };
  }

  window.SGContactsPanel = { syncDevice: syncDevice, mountForget: mountForget, fetchSynced: fetchSynced, nudge: nudge };
})();
