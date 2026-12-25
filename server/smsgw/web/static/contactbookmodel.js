// Contacts page model (Task 58), DOM-free so it runs under node (tests/web/js/contactbookmodel.test.js) and in the browser
// (window.SGContactBook): list filtering, initials, badges and sync-state info, the add/edit form (validation, request body, server
// error texts), the delete copy and the paths of the per-contact links. PRIVACY: like contactsmodel.js nothing here touches web storage.
(function (root) {
  "use strict";
  var C = (typeof module !== "undefined" && module.exports) ? require("./contactsmodel.js") : root.SGContacts;

  var PAGE_SIZE = 100, MAX_NAME = 200, MAX_NOTES = 2000, MAX_NUMBERS = 20, MAX_LABEL = 40, USABLE = ["online", "stale", "unreachable"];

  // ---- list ----
  // Contacts matching `q` (a name word prefix, a name fragment, or digits inside a number), best match first, otherwise in the
  // given (server) order. An empty query returns everything.
  function filter(contacts, q) {
    var f = C.fold(q), digits = C.queryDigits(q);
    if (!f && !digits.length) { return contacts.slice(); }
    var tokens = f ? f.split(" ") : [], out = [];
    contacts.forEach(function (c, i) {
      var nf = c._fold !== undefined ? c._fold : C.fold(c.name), nw = c._words || C.words(nf), s = -1;
      if (tokens.length && tokens.every(function (t) { return nw.some(function (w) { return w.indexOf(t) === 0; }); })) { s = 0; }
      else if (f && nf.indexOf(f) >= 0) { s = 1; }
      else if (digits.length && (c.numbers || []).some(function (n) {
        var d = C.digitsOf(n.number); return digits.some(function (q2) { return d.indexOf(q2) >= 0; });
      })) { s = 2; }
      if (s >= 0) { out.push({ c: c, s: s, i: i }); }
    });
    out.sort(function (a, b) { return a.s - b.s || a.i - b.i; });
    return out.map(function (x) { return x.c; });
  }
  function visibleSlice(list, shown) { return { rows: list.slice(0, shown), more: Math.max(0, list.length - shown) }; }
  function countText(shownTotal, total, q) {
    if (!total) { return "No contacts."; }
    if (q) { return shownTotal + (shownTotal === 1 ? " contact matches." : " contacts match.") ; }
    return total + (total === 1 ? " contact." : " contacts.");
  }

  // ---- row ----
  function initials(name) {
    var w = (String(name || "").match(/[\p{L}\p{N}]+/gu) || []).slice(0, 2);
    if (!w.length) { return "#"; }
    return w.map(function (x) { return x.charAt(0); }).join("").toUpperCase();
  }
  function hue(name) {            // 0..5: picks a CSS class (no inline styles under the CSP)
    var h = 0, s = String(name || "");
    for (var i = 0; i < s.length; i++) { h = (h * 31 + s.charCodeAt(i)) >>> 0; }
    return h % 6;
  }
  function badges(c) {
    var b = [];
    if (c.source === "phone") { b.push({ key: "phone", text: "phone" }); }
    if (c.sync_state === "web_only") { b.push({ key: "web-only", text: "web only" }); }
    if (c.edited) { b.push({ key: "edited", text: "edited" }); }
    return b;
  }
  var REASONS = {
    no_permission: "Allow contact editing in the app",
    expired: "The phone did not answer in time. Save again to retry",
    not_found: "The contact was not found on the phone",
    dependency_failed: "The contact could not be added to the phone",
    error: "The phone could not apply the change"
  };
  function reasonText(code) { return REASONS[code] || "The phone could not apply the change"; }
  // null for a plain synced contact (the "phone" badge says it all)
  function syncInfo(c) {
    if (c.sync_state === "pending") { return { state: "pending", icon: "circle-dashed", label: "Waiting for the phone", text: "" }; }
    if (c.sync_state === "failed") { var r = reasonText(c.sync_reason); return { state: "failed", icon: "circle-x", label: "Not saved to the phone: " + r, text: r }; }
    if (c.sync_state === "on_phone" && (c.source === "web" || c.edited)) { return { state: "on-phone", icon: "circle-check", label: "Saved to the phone", text: "" }; }
    return null;
  }
  function primaryNumber(c) { return (c.numbers && c.numbers[0] && c.numbers[0].number) || ""; }
  // Unique, specific accessible names (two contacts may share a name, so the first number goes in too)
  function rowLabel(c) { var n = primaryNumber(c); return (c.name || C.formatNumber(n)) + (c.name && n ? " (" + C.formatNumber(n) + ")" : ""); }
  function sendPath(number) { return "/?to=" + encodeURIComponent(number); }
  function conversationPath(number) { return "/conversation/" + encodeURIComponent(number); }
  // Task 64: files dropped on a contact row open a composer for that contact. What the row says while a file is dragged over it, the
  // choices of the number picker (primary number first), and whether a drag carries files (non-file drags are ignored).
  function dropHint(c) { return "Drop files to message " + (c.name || C.formatNumber(primaryNumber(c))); }
  function numberChoices(c) {
    return (c.numbers || []).map(function (n) { return { value: n.number, text: C.formatNumber(n.number) + (n.label ? " (" + n.label + ")" : "") }; });
  }
  function hasFiles(types) { return !!types && Array.prototype.indexOf.call(types, "Files") >= 0; }
  // `?to=` of the Messages page: a typed number or null
  function toParam(search) {
    var m = /[?&]to=([^&]*)/.exec(String(search || ""));
    if (!m) { return null; }
    var v; try { v = decodeURIComponent(m[1].replace(/\+/g, " ")); } catch (e) { return null; }
    var r = C.validateTyped(v);
    return r.ok ? r.value : null;
  }

  // ---- form ----
  function deviceOptions(devices) {
    return (devices || []).filter(function (d) { return USABLE.indexOf(d.status) >= 0; })
      .map(function (d) { return { id: d.id, name: d.name, isDefault: !!d.is_default }; });
  }
  function emptyForm(devices) {
    var opts = deviceOptions(devices), def = opts.filter(function (o) { return o.isDefault; })[0] || opts[0];
    return { id: null, name: "", notes: "", numbers: [{ number: "", label: "" }], device_id: def ? def.id : null, deviceLocked: false, options: opts };
  }
  function formFrom(c, devices) {
    return { id: c.id, name: c.name || "", notes: c.notes || "",
             numbers: (c.numbers || []).map(function (n) { return { number: n.number, label: n.label || "" }; }),
             device_id: c.device_id || null, deviceLocked: true, options: deviceOptions(devices) };
  }
  function saveNote(form) {
    if (!form.device_id) { return "Kept on the gateway only: it is not saved to any phone."; }
    return "Saved to your phone the next time it is online.";
  }
  // -> {ok, errors: {name, notes, numbers: [text|""], list}, body}. The server stays authoritative (E.164, region).
  function validate(form) {
    var errors = { name: "", notes: "", numbers: [], list: "" }, nums = [];
    var name = String(form.name || "").trim();
    if (!name) { errors.name = "Enter a name."; } else if (name.length > MAX_NAME) { errors.name = "The name is too long (at most 200 characters)."; }
    if (String(form.notes || "").length > MAX_NOTES) { errors.notes = "The note is too long (at most 2000 characters)."; }
    (form.numbers || []).forEach(function (n, i) {
      var raw = String(n.number || "").trim(), label = String(n.label || "").trim(), msg = "";
      if (!raw && !label) { errors.numbers[i] = ""; return; }
      var v = C.validateTyped(raw);
      if (!v.ok) { msg = C.reasonText(v.reason); }
      else if (label.length > MAX_LABEL) { msg = "The label is too long (at most 40 characters)."; }
      errors.numbers[i] = msg;
      if (!msg) { nums.push({ number: raw, label: label }); }
    });
    if (!nums.length && !errors.numbers.some(Boolean)) { errors.list = "Add at least one phone number."; }
    if (nums.length > MAX_NUMBERS) { errors.list = "A contact can have at most 20 numbers."; }
    var ok = !errors.name && !errors.notes && !errors.list && !errors.numbers.some(Boolean);
    var body = { name: name, numbers: nums, notes: String(form.notes || "").trim() };
    if (!form.deviceLocked) { body.device_id = form.device_id || null; }
    return { ok: ok, errors: errors, body: ok ? body : null };
  }
  var SERVER_ERRORS = {
    bad_name: "The name is not valid (1 to 200 characters).", bad_notes: "The note is too long (at most 2000 characters).",
    bad_numbers: "Add at least one phone number.", bad_number: "One of the numbers is not valid.",
    invalid_number: "One of the numbers is not a valid phone number. Include the country code or use the national format.",
    too_many_numbers: "A contact can have at most 20 numbers.",
    contact_limit_exceeded: "You have reached the limit of 5000 contacts created in the web app.",
    device_not_available: "That phone is not connected any more. Choose another phone or web only.",
    not_found: "That contact no longer exists. The list has been reloaded.",
    rate_limited: "Too many changes in a short time. Try again in a little while."
  };
  function errorText(res) {
    var d = res && res.data;
    if (res && res.status === 429) { return SERVER_ERRORS.rate_limited; }
    if (d && SERVER_ERRORS[d.error]) { return SERVER_ERRORS[d.error]; }
    return "The change could not be saved (error " + (res ? res.status : "network") + ").";
  }
  // "+61 412 345 678 is also on Anna, Bob" for each duplicate warning; byId = {id: contact}
  function warningText(warnings, byId) {
    return (warnings || []).map(function (w) {
      var who = (w.contact_ids || []).map(function (id) { var c = byId[id]; return c ? c.name || C.formatNumber(w.number) : "another contact"; });
      return C.formatNumber(w.number) + " is also on " + who.join(", ") + ".";
    }).join(" ");
  }

  // ---- delete ----
  function onPhone(c) { return !!c.device_id && c.sync_state !== "web_only"; }
  function deleteCopy(c) {
    var name = c.name || C.formatNumber(primaryNumber(c));
    if (onPhone(c)) {
      return { title: "Delete " + name + "?", text: "This also deletes the contact from your phone (it is removed from the phone's address book).",
               note: "The phone applies it the next time it is online." };
    }
    return { title: "Delete " + name + "?", text: "The contact is removed from the gateway. The phone's contact list is not changed.", note: "" };
  }
  function savedText(c, created) {
    var what = created ? "Contact added" : "Contact saved";
    if (c.sync_state === "pending") { return what + ". It is saved to your phone the next time it is online."; }
    return what + ".";
  }
  function hasPending(contacts) { return contacts.some(function (c) { return c.sync_state === "pending"; }); }

  var api = { filter: filter, visibleSlice: visibleSlice, countText: countText, initials: initials, hue: hue, badges: badges,
              reasonText: reasonText, syncInfo: syncInfo, rowLabel: rowLabel, primaryNumber: primaryNumber, sendPath: sendPath, dropHint: dropHint, numberChoices: numberChoices, hasFiles: hasFiles,
              conversationPath: conversationPath, toParam: toParam, deviceOptions: deviceOptions, emptyForm: emptyForm, formFrom: formFrom,
              saveNote: saveNote, validate: validate, errorText: errorText, warningText: warningText, onPhone: onPhone,
              deleteCopy: deleteCopy, savedText: savedText, hasPending: hasPending, PAGE_SIZE: PAGE_SIZE,
              MAX_NUMBERS: MAX_NUMBERS, MAX_NAME: MAX_NAME, MAX_NOTES: MAX_NOTES };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGContactBook = api; }
})(this);
