// Advanced settings of the send forms (Task 52), DOM-free so it runs under node (tests/web/js/composeadv.test.js) and in the
// browser (window.SGComposeAdv). The device and SIM pickers sit in a collapsed disclosure; this module decides which phone and
// SIM are used while the user has not touched them, when to show the "Sending from <phone>" hint, and the summary of changes.
(function (root) {
  "use strict";

  var CONNECTED = { online: true, stale: true };
  function isConnected(d) { return !!d && CONNECTED[d.status] === true; }
  function byId(list, id) { return (list || []).filter(function (d) { return d.id === id; })[0] || null; }

  function defaultDevice(devices) {
    var list = devices || [];
    return list.filter(function (d) { return d.is_default; })[0] || list[0] || null;
  }

  // The SIM preselected for a device (null = "Phone default"): the device's default_sim, else the SIM flagged is_default.
  function defaultSim(dev) {
    if (!dev) { return null; }
    if (dev.default_sim !== null && dev.default_sim !== undefined) { return dev.default_sim; }
    var s = (dev.sims || []).filter(function (x) { return x.is_default; })[0];
    return s ? s.subscription_id : null;
  }

  // Device id to select. A device the user chose stays (while it still exists). Otherwise the default phone, or, when that one
  // is not connected, the first connected phone (so the form works without opening Advanced settings).
  function pickDevice(devices, currentId, touched) {
    var list = devices || [];
    if (touched && byId(list, currentId)) { return currentId; }
    var def = defaultDevice(list);
    if (!def) { return ""; }
    if (isConnected(def)) { return def.id; }
    var other = list.filter(isConnected)[0];
    return (other || def).id;
  }

  // "Sending from <phone>": only when the default phone is not connected and another, connected phone is selected.
  function hint(devices, selectedId) {
    var def = defaultDevice(devices), sel = byId(devices, selectedId);
    if (def && sel && sel.id !== def.id && !isConnected(def) && isConnected(sel)) {
      return { show: true, text: "Sending from " + sel.name };
    }
    return { show: false, text: "" };
  }

  // Compact summary shown next to the toggle once the user changed something (compared with what an untouched form would use).
  function summary(devices, selectedId, simValue, simText) {
    var sel = byId(devices, selectedId);
    if (!sel) { return { show: false, text: "" }; }
    var untouched = byId(devices, pickDevice(devices, "", false));
    var def = defaultSim(sel);
    var changed = (untouched && untouched.id !== sel.id) ? true : String(simValue === undefined || simValue === null ? "" : simValue) !== (def === null ? "" : String(def));
    if (!changed) { return { show: false, text: "" }; }
    return { show: true, text: "Device: " + sel.name + " · SIM: " + simText };
  }

  var api = { isConnected: isConnected, defaultDevice: defaultDevice, defaultSim: defaultSim, pickDevice: pickDevice, hint: hint, summary: summary };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGComposeAdv = api; }
})(this);
