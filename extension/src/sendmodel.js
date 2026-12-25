// Pure helpers for the Send tab: contact suggestions for the To field and the device / SIM choices under Advanced.
(function (root) {
  "use strict";
  function fold(s) { return String(s || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().trim(); }
  function digits(s) { return String(s || "").replace(/\D/g, ""); }

  // suggest(contacts, query, limit) -> [{name, number}] best first: a query word that starts a name word, then the query inside
  // the name, then the query's digits inside a number (a leading national 0 is ignored, so 0412... finds +61412...).
  function suggest(contacts, query, limit) {
    var q = fold(query), d = digits(query).replace(/^0+/, ""), words = q ? q.split(/\s+/) : [], out = [];
    if (!q && !d) { return out; }
    (contacts || []).forEach(function (c) {
      if (!c || !c.name) { return; }
      var name = fold(c.name), nw = name.split(/\s+/), rank = -1;
      if (words.length && words.every(function (w) { return nw.some(function (x) { return x.indexOf(w) === 0; }); })) { rank = 0; }
      else if (q && name.indexOf(q) >= 0) { rank = 1; }
      (c.numbers || []).forEach(function (n) {
        var r = rank;
        if (r < 0 && d.length >= 3 && digits(n.number).indexOf(d) >= 0) { r = 2; }
        if (r >= 0 && n.number) { out.push({ name: c.name, number: n.number, label: n.label || "", rank: r }); }
      });
    });
    out.sort(function (a, b) { return a.rank - b.rank || fold(a.name).localeCompare(fold(b.name)); });
    return out.slice(0, limit || 6);
  }

  function simLabel(s) { return (s.number || s.label || "SIM " + s.subscription_id) + (s.number && s.label ? " (" + s.label + ")" : ""); }
  function usable(devices) { return (devices || []).filter(function (d) { return d.status === "active"; }); }

  // choices(devices) -> {devices:[{id,label,isDefault}], showDevice, defaultId}; only connected (active) phones can be sent from.
  function deviceChoices(devices) {
    var list = usable(devices), def = list.filter(function (d) { return d.is_default; })[0] || list[0] || null;
    return { devices: list.map(function (d) { return { id: d.id, label: d.name || d.id, isDefault: !!d.is_default }; }),
             showDevice: list.length > 1, defaultId: def ? def.id : "" };
  }
  // simChoices(device) -> [{value, label}] with "" meaning the device's default SIM; empty when there is nothing to choose.
  function simChoices(device) {
    var sims = (device && device.sims) || [];
    if (sims.length < 2) { return []; }
    var def = sims.filter(function (s) { return s.is_default; })[0];
    return [{ value: "", label: "Default" + (def ? " (" + simLabel(def) + ")" : "") }].concat(
      sims.map(function (s) { return { value: String(s.subscription_id), label: simLabel(s) }; }));
  }
  function hasAdvanced(devices) {
    var list = usable(devices);
    return list.length > 1 || list.some(function (d) { return simChoices(d).length > 0; });
  }
  // sendOptions({deviceId, sim}) -> the extra body fields; an untouched choice sends nothing (the server picks its default).
  function sendOptions(sel) {
    var o = {};
    if (sel && sel.deviceId) { o.device_id = sel.deviceId; }
    if (sel && sel.sim !== undefined && sel.sim !== "") { o.sim = Number(sel.sim); }
    return o;
  }
  var api = { suggest: suggest, deviceChoices: deviceChoices, simChoices: simChoices, hasAdvanced: hasAdvanced, sendOptions: sendOptions, simLabel: simLabel };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGSend = api; }
})(typeof self !== "undefined" ? self : this);
