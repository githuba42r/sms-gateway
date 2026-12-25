// Recipient field (Task 41): an ARIA 1.2 combobox (role=combobox input + role=listbox popup + aria-activedescendant) that suggests
// synced contacts and turns the choice (or any typed number) into removable chips. Ranking/validation/chips are in
// contactsmodel.js (node-tested); this file is the DOM glue. Contacts live in page memory only (contactsmodel store); nothing is
// written to web storage. No inline styles or scripts: visibility is the `hidden` attribute, looks come from app.css classes.
//
// Keys (input): Down/Up open and move the active suggestion (aria-activedescendant), Home/End jump to first/last while a suggestion
// is active (otherwise they move the caret), Enter adds the active suggestion or else the typed number, Comma/Semicolon add the typed
// number, Escape closes the list, Tab adds the active suggestion / a valid typed number then moves on, Backspace/Delete on an empty
// input remove the last chip. A chip's remove button also answers Backspace/Delete.
(function () {
  "use strict";
  var SG = window.SG, C = window.SGContacts, P = window.SGContactsPanel;
  var $ = function (id) { return document.getElementById(id); };

  function mount(opts) {
    opts = opts || {};
    var input = $("to"), listbox = $("to-listbox"), chipsEl = $("to-chips"), statusEl = $("to-status"), errEl = $("to-error"),
        noteEl = $("contacts-note"), syncBtn = $("contacts-sync"), menu = $("contacts-sync-menu"),
        forgetOpen = $("contacts-forget-reset-open");
    var chips = C.createChips(C.MAX_RECIPIENTS);
    var store = C.createStore({ fetchPage: function (q) { return SG.api("GET", "/api/v1/contacts" + q); } });
    var results = [], active = -1, devices = [], loadStarted = false;

    // ---- messages ----
    function say(text) { statusEl.textContent = text; }
    function showError(text) {
      errEl.textContent = text; errEl.hidden = !text;
      if (text) { input.setAttribute("aria-invalid", "true"); } else { input.removeAttribute("aria-invalid"); }
    }
    function note(text, kind) {
      noteEl.className = "muted small contacts-note" + (kind ? " " + kind : "");
      if (kind === "ok" && text) { SG.toast.show(noteEl, text); }      // Task 63: a green note goes after 15 s, with a close button
      else { SG.toast.show(noteEl, ""); noteEl.textContent = text || ""; }
    }
    // Task 52: the "Last synced" line and the empty-state hint are gone from the send form (the Devices page still shows them);
    // only the result of a sync / forget the user just asked for is announced, inside the Advanced settings region.

    // ---- listbox ----
    function setExpanded(v) { input.setAttribute("aria-expanded", v ? "true" : "false"); listbox.hidden = !v; }
    function setActive(i) {
      if (active >= 0 && listbox.children[active]) { listbox.children[active].setAttribute("aria-selected", "false"); }
      active = i;
      if (i >= 0 && listbox.children[i]) {
        var o = listbox.children[i];
        o.setAttribute("aria-selected", "true");
        input.setAttribute("aria-activedescendant", o.id);
        if (o.scrollIntoView) { o.scrollIntoView({ block: "nearest" }); }
      } else { input.removeAttribute("aria-activedescendant"); }
    }
    function closeList() { setExpanded(false); setActive(-1); }
    function renderOptions() {
      SG.clear(listbox);
      var multi = store.deviceCount() > 1;
      results.forEach(function (s, i) {
        var li = SG.el("li", { role: "option", id: "to-opt-" + i, class: "opt", "aria-selected": "false" },
          SG.el("span", { class: "opt-name", text: SG.clean(s.contact.name) || C.formatNumber(s.number) }), " ",
          SG.el("span", { class: "opt-num", text: C.formatNumber(s.number) }), " ",
          s.label ? SG.el("span", { class: "opt-label", text: SG.clean(s.label) }) : null, " ",
          multi && store.deviceName(s.contact.device_id) ? SG.el("span", { class: "opt-dev", text: SG.clean(store.deviceName(s.contact.device_id)) }) : null);
        li.addEventListener("click", function () { choose(i); });
        listbox.appendChild(li);
      });
    }
    function update() {
      var q = input.value.trim();
      if (!q) { results = []; closeList(); say(""); return; }
      results = store.search(q, C.MAX_SUGGESTIONS);
      renderOptions();
      setActive(-1);
      setExpanded(results.length > 0);
      say(store.state() === "loading" ? "Loading contacts…" : C.suggestionCountText(results.length));
    }
    listbox.addEventListener("mousedown", function (e) { e.preventDefault(); });      // keep keyboard focus in the input

    // ---- chips ----
    function renderChips() {
      SG.clear(chipsEl);
      chips.list().forEach(function (c, i) {
        var li = SG.el("li", { class: "rchip" }, SG.el("span", { class: "rchip-text" },
          c.name ? SG.el("strong", { text: SG.clean(c.name) + " " }) : null, SG.clean(c.display)));
        var b = SG.iconButton({ icon: "x", label: C.removeLabel({ name: SG.clean(c.name), display: SG.clean(c.display) }), kind: "subtle",
                                onclick: function () { removeAt(i); } });
        b.addEventListener("keydown", function (e) {
          if (e.key === "Backspace" || e.key === "Delete") { e.preventDefault(); removeAt(i); }
        });
        li.appendChild(b);
        chipsEl.appendChild(li);
      });
    }
    function removeAt(i) {
      var gone = chips.remove(i);
      renderChips();
      if (gone) { say("Removed " + C.chipLabel({ name: gone.name, display: gone.display }) + ". " + countText()); }
      input.focus();
    }
    function countText() { var n = chips.count(); return n + (n === 1 ? " recipient." : " recipients."); }

    function choose(i) {
      var s = results[i];
      if (!s) { return; }
      var r = chips.addSuggestion(s);
      if (!r.ok) { showError(C.reasonText(r.reason)); return; }
      showError("");
      input.value = "";
      closeList(); results = [];
      renderChips();
      say("Added " + C.chipLabel({ name: SG.clean(s.contact.name), display: C.formatNumber(s.number) }) + ". " + countText());
      input.focus();
    }

    // Adds what is typed (split on commas/semicolons/line breaks). Stops at the first part that is not acceptable and leaves it
    // (and the rest) in the input with an inline message. Returns true when the input ended up empty.
    function commitTyped() {
      var parts = C.splitTyped(input.value);
      if (!parts.length) { input.value = ""; return true; }
      for (var i = 0; i < parts.length; i++) {
        var r = chips.addTyped(parts[i]);
        if (!r.ok) {
          input.value = parts.slice(i).join(", ");
          showError(C.reasonText(r.reason));
          renderChips();
          return false;
        }
      }
      input.value = ""; showError(""); renderChips(); closeList(); results = [];
      say("Added. " + countText());
      return true;
    }

    // ---- input events ----
    input.addEventListener("focus", function () {
      if (!loadStarted) {      // lazy: the first focus loads every page once, in memory only
        loadStarted = true;
        store.ensureLoaded().then(function () { update(); });
      }
    });
    input.addEventListener("input", function () {
      showError("");
      if (/[,;\n]/.test(input.value) && /[,;\n]\s*$/.test(input.value)) { commitTyped(); return; }     // a pasted list or a typed comma
      update();
    });
    input.addEventListener("blur", function () {
      closeList();
      if (input.value.trim()) { commitTyped(); }
    });
    input.addEventListener("keydown", function (e) {
      var open = !listbox.hidden, n = results.length;
      switch (e.key) {
        case "ArrowDown":
          e.preventDefault();
          if (!open) { update(); if (!results.length) { return; } setActive(0); return; }
          setActive(active + 1 >= n ? 0 : active + 1); break;
        case "ArrowUp":
          e.preventDefault();
          if (!open) { update(); if (!results.length) { return; } setActive(results.length - 1); return; }
          setActive(active <= 0 ? n - 1 : active - 1); break;
        case "Home": if (open && active >= 0) { e.preventDefault(); setActive(0); } break;
        case "End": if (open && active >= 0) { e.preventDefault(); setActive(n - 1); } break;
        case "Enter":
          if (open && active >= 0) { e.preventDefault(); choose(active); }
          else if (input.value.trim()) { e.preventDefault(); commitTyped(); }
          break;
        case "," : case ";":
          e.preventDefault(); if (input.value.trim()) { commitTyped(); } break;
        case "Escape":
          if (open) { e.preventDefault(); e.stopPropagation(); closeList(); } break;
        case "Tab":
          if (open && active >= 0) { choose(active); }
          else if (input.value.trim()) { commitTyped(); }
          closeList();
          break;
        case "Backspace": case "Delete":
          if (!input.value && chips.count()) { e.preventDefault(); removeAt(chips.count() - 1); }
          break;
        default: break;
      }
    });

    // ---- sync buttons ----
    function syncOne(d, btn) {
      note("");
      return P.syncDevice({ device: d, button: btn, note: note, onFinished: function () {
        store.reload().then(function () { update(); });
      } });
    }
    function paintSyncControl() {
      SG.clear(menu); menu.hidden = true; syncBtn.setAttribute("aria-expanded", "false");
      if (!devices.length) {
        syncBtn.disabled = true; SG.setIcon(syncBtn, "refresh", "Sync contacts (no device paired yet)"); return;
      }
      syncBtn.disabled = false;
      if (devices.length === 1) {
        SG.setIcon(syncBtn, "refresh", "Sync contacts from " + SG.clean(devices[0].name));
        syncBtn.removeAttribute("aria-haspopup"); syncBtn.removeAttribute("aria-controls"); syncBtn.removeAttribute("aria-expanded");
        return;
      }
      SG.setIcon(syncBtn, "refresh", "Sync contacts: choose a device");
      syncBtn.setAttribute("aria-haspopup", "true"); syncBtn.setAttribute("aria-controls", "contacts-sync-menu");
      syncBtn.setAttribute("aria-expanded", "false");
      devices.forEach(function (d) {
        var b = SG.iconButton({ icon: "refresh", label: "Sync contacts from " + SG.clean(d.name), kind: "default",
                                onclick: function () { menu.hidden = true; syncBtn.setAttribute("aria-expanded", "false"); syncOne(d, b); syncBtn.focus(); } });
        menu.appendChild(SG.el("li", {}, SG.el("span", { text: SG.clean(d.name) + " " }), b));
      });
    }
    syncBtn.addEventListener("click", function () {
      if (devices.length === 1) { syncOne(devices[0], syncBtn); return; }
      var show = menu.hidden;
      menu.hidden = !show; syncBtn.setAttribute("aria-expanded", show ? "true" : "false");
      if (show && menu.querySelector(".icon-btn")) { menu.querySelector(".icon-btn").focus(); }
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && menu && !menu.hidden) { menu.hidden = true; syncBtn.setAttribute("aria-expanded", "false"); syncBtn.focus(); }
    });

    // ---- forget ----
    var forget = P.mountForget("contacts-forget");
    if (forget && forgetOpen) {
      forgetOpen.addEventListener("click", function () {
        forget.open({ scope: "all your devices", request: { method: "DELETE", path: "/api/v1/contacts" }, restoreFocus: forgetOpen,
                      onDone: function () { store.forgetLocal(); closeList(); results = []; note("Synced contacts forgotten.", "ok"); } });
      });
    }


    return {
      setDevices: function (list) { devices = list || []; store.setDevices(devices); paintSyncControl(); },
      // Commits pending typing; returns the recipient list, or null (with an inline message) when there is none / it is invalid.
      recipients: function () {
        if (input.value.trim() && !commitTyped()) { input.focus(); return null; }
        if (!chips.count()) { showError("Add at least one recipient: type a name or a number."); input.focus(); return null; }
        return chips.values();
      },
      showError: showError,
      // Task 58: `?to=` prefill from the Contacts page (a typed number, validated like typed input)
      addTyped: function (raw) { var r = chips.addTyped(raw); renderChips(); return r; },
      chips: chips, store: store
    };
  }

  window.SGRecipient = { mount: mount };
})();
