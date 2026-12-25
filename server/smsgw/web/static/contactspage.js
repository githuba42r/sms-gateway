(function () {
  "use strict";
  // Task 58: the Contacts page. List with search (client side, the whole merged book is loaded into page memory only, like the
  // recipient field), add / edit panel, delete confirmation. What is shown and said is decided in contactbookmodel.js (node-tested);
  // this file is the DOM glue. Nothing is written to web storage.
  var SG = window.SG, C = window.SGContacts, B = window.SGContactBook;
  var $ = function (id) { return document.getElementById(id); };
  var store = C.createStore({ fetchPage: function (q) { return SG.api("GET", "/api/v1/contacts" + q); } });
  var devices = [], shown = B.PAGE_SIZE, query = "", editing = null, formDirty = false, delTarget = null, stopPoll = null;
  var listEl = $("cb-list"), panel = $("cb-form-panel"), form = $("cb-form"), delPanel = $("cb-delete-panel");

  // ---- list ----
  function byId() { var m = {}; store.contacts().forEach(function (c) { m[c.id] = c; }); return m; }
  function rowEl(c) {
    var li = SG.el("li", { class: "cb-row", "data-id": c.id });
    li.appendChild(SG.el("span", { class: "cb-avatar av-" + B.hue(c.name), "aria-hidden": "true", text: B.initials(c.name) }));
    var main = SG.el("div", { class: "cb-main" });
    var top = SG.el("div", { class: "cb-top" }, SG.el("span", { class: "cb-name", text: SG.clean(c.name) || SG.clean(C.formatNumber(B.primaryNumber(c))) }));
    B.badges(c).forEach(function (b) { top.appendChild(SG.el("span", { class: "badge cb-badge cb-badge-" + b.key, text: b.text })); });
    var info = B.syncInfo(c);
    if (info) {
      top.appendChild(SG.el("span", { class: "cb-sync " + info.state, title: info.label }, SG.icon(info.icon),
        SG.el("span", { class: info.text ? "cb-sync-text" : "visually-hidden", text: info.text || info.label })));
    }
    main.appendChild(top);
    var nums = SG.el("ul", { class: "plain cb-numbers-list" });
    c.numbers.forEach(function (n) {
      nums.appendChild(SG.el("li", {}, SG.el("span", { class: "cb-num", text: C.formatNumber(n.number) }),
        n.label ? SG.el("span", { class: "muted small", text: " " + SG.clean(n.label) }) : null));
    });
    main.appendChild(nums);
    if (c.notes) { main.appendChild(SG.el("p", { class: "muted small cb-notes", text: SG.clean(c.notes) })); }
    li.appendChild(main);
    var label = SG.clean(B.rowLabel(c)), num = B.primaryNumber(c);
    li.appendChild(SG.el("div", { class: "cb-actions" },
      SG.iconButton({ icon: "send", label: "Send message to " + label, kind: "subtle", href: B.sendPath(num) }),
      SG.iconButton({ icon: "paperclip", label: "Message " + label + " with attached files", kind: "subtle", cls: "cb-attach",
                     onclick: function (e) { openComposer(c, li, e.currentTarget, null); } }),
      SG.iconButton({ icon: "message", label: "Open conversation with " + label, kind: "subtle", href: B.conversationPath(num) }),
      SG.iconButton({ icon: "edit", label: "Edit " + label, kind: "subtle", onclick: function (e) { openForm(c, e.currentTarget); } }),
      SG.iconButton({ icon: "trash", label: "Delete " + label, kind: "danger", onclick: function (e) { openDelete(c, e.currentTarget, e); } })));
    return li;
  }
  function render() {
    var st = store.state(), all = store.contacts();
    $("cb-error").hidden = st !== "error";
    var list = B.filter(all, query), sl = B.visibleSlice(list, shown);
    SG.clear(listEl);
    sl.rows.forEach(function (c) { listEl.appendChild(rowEl(c)); });
    $("cb-more-row").hidden = sl.more === 0;
    $("cb-empty").hidden = !(st === "ready" && !all.length);
    $("cb-count").textContent = st === "loading" && !all.length ? "Loading contacts…" : (st === "error" ? "" : B.countText(list.length, all.length, query));
    managePoll();
  }
  store.onChange(render);
  $("cb-more").addEventListener("click", function () { shown += B.PAGE_SIZE; render(); });
  $("cb-retry").addEventListener("click", function () { store.reload(); });
  $("cb-search").addEventListener("input", function (e) { query = e.target.value.trim(); shown = B.PAGE_SIZE; render(); });

  // While a change waits for the phone, look again every 10 s (the live stream also asks: contacts.synced).
  function managePoll() {
    var need = B.hasPending(store.contacts());
    if (need && !stopPoll) { stopPoll = SG.poll(function () { store.reload(); }, 10000); }
    if (!need && stopPoll) { stopPoll(); stopPoll = null; }
  }
  if (SG.live) { SG.live.on("contacts.synced", function () { store.reload(); }); }

  // ---- add / edit panel ----
  var rowsEl = $("cb-number-rows"), formState = null;
  function fieldError(id, text) { var e = $(id); e.textContent = text || ""; e.hidden = !text; }
  function readForm() {
    var rows = [];
    rowsEl.querySelectorAll(".cb-numrow").forEach(function (r) { rows.push({ number: r.querySelector("input.cb-number").value, label: r.querySelector("input.cb-label").value }); });
    formState.name = $("cb-name").value; formState.notes = $("cb-notes").value; formState.numbers = rows;
    formState.device_id = formState.deviceLocked ? formState.device_id : ($("cb-device").value || null);
    return formState;
  }
  function paintNumbers(errors) {
    SG.clear(rowsEl);
    formState.numbers.forEach(function (n, i) {
      var num = SG.el("input", { type: "tel", class: "cb-number", id: "cb-number-" + i, autocomplete: "off", placeholder: "+61 412 345 678", "aria-label": "Phone number " + (i + 1), value: n.number });
      var lab = SG.el("input", { type: "text", class: "cb-label", id: "cb-label-" + i, maxlength: "40", autocomplete: "off", placeholder: "mobile", "aria-label": "Label for number " + (i + 1), value: n.label });
      var row = SG.el("div", { class: "cb-numrow" }, num, lab);
      if (formState.numbers.length > 1) {
        row.appendChild(SG.iconButton({ icon: "x", label: "Remove number " + (i + 1), kind: "subtle", onclick: function () {
          readForm(); formState.numbers.splice(i, 1); paintNumbers(); (rowsEl.querySelector("input.cb-number") || $("cb-number-add")).focus(); } }));
      }
      var err = errors && errors.numbers[i];
      if (err) { num.setAttribute("aria-invalid", "true"); row.appendChild(SG.el("p", { class: "field-error", role: "alert", text: err })); }
      rowsEl.appendChild(row);
    });
    $("cb-number-add").hidden = formState.numbers.length >= B.MAX_NUMBERS;
  }
  function paintDevice() {
    var f = $("cb-device-field"), sel = $("cb-device");
    f.hidden = formState.deviceLocked;
    SG.clear(sel);
    sel.appendChild(SG.el("option", { value: "", text: "Web only (not saved to a phone)" }));
    formState.options.forEach(function (o) { sel.appendChild(SG.el("option", { value: o.id, text: SG.clean(o.name) })); });
    sel.value = formState.device_id || "";
    $("cb-save-note").textContent = B.saveNote(formState);
  }
  function openForm(contact, restore) {
    closeDelete();
    formState = contact ? B.formFrom(contact, devices) : B.emptyForm(devices);
    editing = contact ? { id: contact.id, restore: restore } : { id: null, restore: $("cb-add") };
    $("cb-form-title").textContent = contact ? "Edit contact" : "Add contact";
    $("cb-name").value = formState.name; $("cb-notes").value = formState.notes;
    ["cb-name-error", "cb-notes-error", "cb-numbers-error", "cb-form-error"].forEach(function (id) { fieldError(id, ""); });
    $("cb-name").removeAttribute("aria-invalid");
    paintNumbers(); paintDevice();
    panel.hidden = false; panel.scrollIntoView({ block: "nearest" }); panel.focus();
  }
  function closeForm(focus) {
    panel.hidden = true; var r = editing && editing.restore; editing = null;
    if (focus && r && r.isConnected) { r.focus(); } else if (focus) { $("cb-add").focus(); }
  }
  $("cb-add").addEventListener("click", function () { openForm(null); });
  $("cb-cancel").addEventListener("click", function () { closeForm(true); });
  $("cb-number-add").addEventListener("click", function () {
    readForm(); formState.numbers.push({ number: "", label: "" }); paintNumbers();
    var all = rowsEl.querySelectorAll("input.cb-number"); all[all.length - 1].focus();
  });
  $("cb-device").addEventListener("change", function () { readForm(); $("cb-save-note").textContent = B.saveNote(formState); });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var v = B.validate(readForm()), er = v.errors;
    fieldError("cb-name-error", er.name); fieldError("cb-notes-error", er.notes); fieldError("cb-numbers-error", er.list); fieldError("cb-form-error", "");
    if (er.name) { $("cb-name").setAttribute("aria-invalid", "true"); } else { $("cb-name").removeAttribute("aria-invalid"); }
    paintNumbers(er);
    if (!v.ok) {
      var first = er.name ? $("cb-name") : (er.numbers.some(Boolean) ? rowsEl.querySelectorAll("input.cb-number")[er.numbers.findIndex(Boolean)] : (er.list ? rowsEl.querySelector("input.cb-number") : $("cb-notes")));
      if (first) { first.focus(); }
      return;
    }
    var id = editing && editing.id, btn = $("cb-save");
    SG.setBusy(btn, true, "Saving contact");
    SG.api(id ? "PUT" : "POST", "/api/v1/contacts" + (id ? "/" + encodeURIComponent(id) : ""), v.body).then(function (res) {
      SG.setBusy(btn, false);
      if (!res.ok) {
        fieldError("cb-form-error", B.errorText(res));
        if (res.status === 404) { store.reload(); }
        return;
      }
      var warn = B.warningText(res.data.warnings, byId());
      SG.flash(B.savedText(res.data.contact, !id) + (warn ? " " + warn : ""), "ok");
      SG.announce(B.savedText(res.data.contact, !id));
      closeForm(true);
      store.reload();
    });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") { return; }
    if (!delPanel.hidden) { closeDelete(true); } else if (!panel.hidden) { closeForm(true); }
  });

  // ---- delete ----
  // Task 62: the confirm is a popover where the user clicked (popmodel.js decides where; <= 600 px a bottom sheet), as on Conversations.
  var P = window.SGPop;
  function vpSize() { return { w: document.documentElement.clientWidth || window.innerWidth, h: window.innerHeight }; }
  function popAt(anchor, el) {
    el = el || delPanel;
    var s = el.style, sheet = P.isSheet(vpSize());
    el.hidden = false; el.classList.toggle("sheet", sheet);
    s.visibility = "hidden"; s.left = s.top = s.width = s.maxHeight = "";
    if (!sheet) {
      var r = el.getBoundingClientRect(), pl = P.place(anchor, { w: r.width, h: r.height }, vpSize());
      s.left = pl.left + "px"; s.top = pl.top + "px"; s.width = pl.width + "px"; s.maxHeight = pl.maxHeight + "px";
    }
    s.visibility = "";
  }
  delPanel.addEventListener("keydown", function (ev) {      // Tab / Shift+Tab cycle Cancel and Delete
    if (ev.key !== "Tab") { return; }
    var list = [$("cb-delete-cancel"), $("cb-delete-confirm")].filter(function (b) { return !b.disabled; }), at = list.indexOf(document.activeElement);
    ev.preventDefault();
    list[(at + (ev.shiftKey ? -1 : 1) + list.length) % list.length].focus();
  });
  function openDelete(c, restore, ev) {
    closeForm(false); closeComposer("keep", false);
    var copy = B.deleteCopy(c), pointed = !!ev && ev.detail > 0;
    delTarget = { id: c.id, restore: restore };
    $("cb-delete-title").textContent = SG.clean(copy.title); $("cb-delete-text").textContent = copy.text;
    $("cb-delete-note").textContent = copy.note; $("cb-delete-note").hidden = !copy.note;
    popAt(P.anchorFrom({ x: pointed ? ev.clientX : undefined, y: pointed ? ev.clientY : undefined, via: pointed ? "pointer" : "key",
                         rect: restore && restore.getBoundingClientRect ? restore.getBoundingClientRect() : null }));
    $("cb-delete-cancel").focus();
  }
  function closeDelete(focus) {
    delPanel.hidden = true; var t = delTarget; delTarget = null;
    if (focus && t && t.restore && t.restore.isConnected) { t.restore.focus(); }
  }
  $("cb-delete-cancel").addEventListener("click", function () { closeDelete(true); });
  $("cb-delete-confirm").addEventListener("click", function () {
    if (!delTarget) { return; }
    var t = delTarget, btn = $("cb-delete-confirm");
    SG.setBusy(btn, true, "Deleting contact");
    SG.api("DELETE", "/api/v1/contacts/" + encodeURIComponent(t.id), { confirm: "delete" }).then(function (res) {
      SG.setBusy(btn, false);
      if (!res.ok && res.status !== 404) { SG.flash("Could not delete the contact: " + B.errorText(res)); return; }
      closeDelete(false);
      var gone = drafts.drop(t.id); if (gone) { window.SGMms.dispose(gone.d); }       // the contact is gone: so is its draft
      SG.flash(res.ok && res.data.also_on_phone ? "Contact deleted. It is removed from your phone the next time it is online." : "Contact deleted.", "ok");
      $("cb-search").focus();
      store.reload();
    });
  });

  // ---- Task 64: files dropped on a contact row (or the row's attach button) open the Messages composer beside the row ----
  var cp = $("cp-panel"), target = null, lastName = "", cpMounted = false, devicesReady = null, hot = null;
  function ensureComposer() {
    if (cpMounted) { return devicesReady; }
    cpMounted = true;
    var resolve; devicesReady = new Promise(function (r) { resolve = r; });
    window.SGCompose.mount(window.SGMms.composeOptions({
      number: function () { return target ? $("cp-number").value || target.number : ""; },
      onDevices: function () { resolve(); },
      onJob: function (job) {
        var name = lastName;       // set by onSent, which runs first: the contact the message went to, even if the panel has moved on
        window.SGCompose.track(job, function (st, d) {
          if (st === "failed") { SG.flash("Message to " + name + " failed" + (d && d.error ? ": " + SG.clean(d.error) : "") + "."); }
          else if (st === "sent" || st === "delivered") { SG.flash("Message to " + name + " " + st + ".", "ok"); }
        });
      },
      onSent: function (jobs, d) {
        // a send that finished after the user opened another contact must not close that contact's panel (H2)
        if (d && d.label) { lastName = d.label; }
        if (!d || window.SGMms.isCurrent(d)) { closeComposer("sent", true); }
        SG.flash("Message to " + lastName + " queued.", "ok");
      }
    }));
    window.SGMms.mount({ pane: "cp-panel", number: function () { return target ? target.number : ""; } });
    return devicesReady;
  }
  function placeComposer(opening) {
    if (!target || (cp.hidden && !opening)) { return; }
    var row = listEl.querySelector('li.cb-row[data-id="' + target.id + '"]'), r = row ? row.getBoundingClientRect() : null;
    popAt(P.anchorFrom({ via: "key", rect: r || { left: 8, top: 8, right: 8, bottom: 8 } }), cp);
  }
  if (window.ResizeObserver) { new ResizeObserver(function () { if (!cp.hidden && !cp.classList.contains("sheet")) { placeComposer(); } }).observe(cp); }
  // H2/H3: one draft per contact (text, subject, staged files, chosen number). Closing the panel parks it; opening the contact again
  // brings it back; only an explicit Discard or a successful send clears it, and a contact's draft never shows for another contact.
  var drafts = window.SGDraft.create({ isEmpty: function (w) { return window.SGMms.isEmpty(w.d); } });
  function setNumber(num) {
    target.number = num; window.SGMms.setTo(num);
    $("cp-open").setAttribute("href", B.conversationPath(num));
    $("cp-num-fixed").textContent = $("cp-num-field").hidden ? C.formatNumber(num) : "";
  }
  function openComposer(c, row, restore, files) {
    closeForm(false); closeDelete(false);
    var ready = ensureComposer(), choices = B.numberChoices(c), sel = $("cp-number");
    if (!choices.length) { return; }
    var same = target && target.id === c.id && !cp.hidden;
    if (!same) {
      closeComposer("keep", false);                            // another contact's panel is open: park its draft, show only this one's
      var w = drafts.take(c.id), first = choices[0].value;
      var num = w && choices.some(function (o) { return o.value === w.number; }) ? w.number : first;
      target = { id: c.id, restore: restore || row.querySelector(".cb-attach"), name: SG.clean(c.name) || C.formatNumber(B.primaryNumber(c)), number: num };
      window.SGMms.swap(w ? w.d : null, num, target.name);
    } else if (restore) { target.restore = restore; }
    $("cp-name").textContent = lastName = target.name;
    SG.clear(sel);
    choices.forEach(function (o) { sel.appendChild(SG.el("option", { value: o.value, text: o.text })); });
    sel.value = target.number; $("cp-num-field").hidden = choices.length < 2;
    setNumber(target.number);
    placeComposer(true);
    $("text").focus();
    if (files && files.length) { ready.then(function () { window.SGMms.addFiles(files); }); }
  }
  // how: "keep" (Escape, the close button, a Delete confirm opening: the draft is parked), "discard" (the explicit control), "sent"
  function closeComposer(how, focus) {
    if (cp.hidden) { return; }
    cp.hidden = true;
    var t = target; target = null;
    var out = window.SGMms.swap(null, "");
    if (how === "keep" && t) { drafts.save(t.id, { d: out, number: t.number }); }
    else if (how === "discard") { window.SGMms.dispose(out); }
    if (focus && t && t.restore && t.restore.isConnected) { t.restore.focus(); }
  }
  $("cp-number").addEventListener("change", function () { setNumber(this.value); window.SGMms.refresh(); });
  $("cp-close").addEventListener("click", function () { closeComposer("keep", true); });
  $("cp-discard").addEventListener("click", function () { closeComposer("discard", true); SG.flash("Draft discarded.", "ok"); });
  document.addEventListener("keydown", function (e) {      // capture: the Advanced settings popup (popover.js) takes the first Escape
    if (e.key === "Escape" && !cp.hidden && $("adv-pop").hidden) { closeComposer("keep", true); }
  }, true);
  function rowOf(ev) { return ev.target && ev.target.closest ? ev.target.closest("li.cb-row") : null; }
  function clearHot() { if (hot) { hot.classList.remove("drop-target"); hot = null; } }
  listEl.addEventListener("dragover", function (ev) {
    if (!B.hasFiles(ev.dataTransfer && ev.dataTransfer.types)) { return; }
    var li = rowOf(ev);
    if (!li) { clearHot(); return; }
    ev.preventDefault(); ev.dataTransfer.dropEffect = "copy";
    if (li !== hot) { clearHot(); hot = li; li.classList.add("drop-target"); var c = byId()[li.getAttribute("data-id")]; if (c) { SG.announce(B.dropHint(c)); } }
  });
  listEl.addEventListener("dragleave", function (ev) { if (hot && !hot.contains(ev.relatedTarget)) { clearHot(); } });
  listEl.addEventListener("drop", function (ev) {
    if (!B.hasFiles(ev.dataTransfer && ev.dataTransfer.types)) { return; }
    var li = rowOf(ev), c = li && byId()[li.getAttribute("data-id")];
    clearHot();
    if (!c) { return; }
    ev.preventDefault();
    openComposer(c, li, null, Array.prototype.slice.call(ev.dataTransfer.files));
  });
  // a file dropped anywhere else must not navigate the page away
  window.addEventListener("dragover", function (ev) { if (B.hasFiles(ev.dataTransfer && ev.dataTransfer.types)) { ev.preventDefault(); } });
  window.addEventListener("drop", function (ev) { if (B.hasFiles(ev.dataTransfer && ev.dataTransfer.types)) { ev.preventDefault(); } });

  // ---- start ----
  render();
  store.ensureLoaded();
  SG.api("GET", "/api/v1/devices").then(function (res) {
    devices = (res.ok && res.data && res.data.devices) || [];
    store.setDevices(devices);
  });
})();
