// Devices: the in-page "Remove device" confirmation (Task 43; same pattern as the Reset / Forget panels: tick "I understand",
// Cancel / Escape abort and restore focus, no browser dialog; the state machine is SGFcmLogic.confirmStep). The DELETE is only
// sent from the red confirm button. Markup: templates/_device_remove.html (ids <prefix>-reset-*).
(function () {
  "use strict";
  var SG = window.SG, L = window.SGFcmLogic, D = window.SGDevices;

  // open(target): {device:{id,name}, restoreFocus: element | () => element, onDone(data)}
  function mountRemove(prefix) {
    var $ = function (s) { return document.getElementById(prefix + "-reset-" + s); };
    var panel = $("panel");
    if (!panel) { return null; }
    var ack = $("ack"), confirm = $("confirm"), cancel = $("cancel"), title = $("title"), scope = $("scope"), conseq = $("consequence");
    var state = L.confirmInitial(), target = null;
    function paint() { panel.hidden = !state.open; ack.checked = state.ticked; confirm.disabled = !L.canConfirm(state); }
    function dispatch(ev) { state = L.confirmStep(state, ev); paint(); return state; }
    function focusBack() {
      var f = target && target.restoreFocus;
      if (typeof f === "function") { f = f(); }
      if (f && document.body.contains(f)) { f.focus(); } else { var first = document.querySelector("#devices button"); if (first) { first.focus(); } }
    }
    function close(focus) { dispatch({ type: "cancel" }); if (focus) { focusBack(); } }
    ack.addEventListener("change", function () { dispatch({ type: "tick", value: ack.checked }); });
    cancel.addEventListener("click", function () { close(true); });
    document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && state.open) { close(true); } });
    confirm.addEventListener("click", function () {
      if (!dispatch({ type: "confirm" }).fire || !target) { return; }
      var t = target, req = D.removeRequest(t.device.id);
      SG.setBusy(confirm, true, "Removing the device");
      SG.api(req.method, req.path, req.body).then(function (res) {
        SG.setBusy(confirm, false);
        if (!res.ok) { SG.flash("Could not remove the device: " + SG.errorText(res)); return; }
        var text = D.removeDoneText(res.data), hint = res.data && res.data.phone_notified === false ? D.reasonHint(res.data.reason) : "";
        SG.flash(hint ? text + " " + hint : text, res.data && res.data.phone_notified ? "ok" : "warn");
        SG.announce(text);
        if (t.onDone) { t.onDone(res.data); }
      });
    });
    paint();
    return {
      open: function (t) {
        target = t;
        var copy = D.removeCopy(SG.clean(t.device.name));
        title.textContent = copy.title; scope.textContent = SG.clean(t.device.name); conseq.textContent = copy.consequence;
        dispatch({ type: "open" }); panel.focus();
      },
      close: function () { close(false); },
      isOpen: function () { return state.open; }
    };
  }

  window.SGDeviceRemove = { mountRemove: mountRemove };
})();
