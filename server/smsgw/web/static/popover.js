// Popovers (Task 52): a button [data-popover=<id>] (aria-expanded / aria-controls) shows or hides a non-modal dialog. Used by the
// recipient help and the send form's Advanced settings. Closes on a second press, the popup's [data-popover-close] button,
// Escape (focus returns to the button) and a press outside (focus stays where the user put it). With data-popover-focus the
// first control inside receives focus on open; otherwise opening moves no focus. The popups start `hidden` in the markup (so they
// never flash on page load) and their buttons are un-hidden here.
(function () {
  "use strict";
  var doc = document, pops = [];

  function make(btn) {
    var pop = doc.getElementById(btn.getAttribute("data-popover"));
    if (!pop) { return; }
    var focusIn = btn.hasAttribute("data-popover-focus");
    function isOpen() { return !pop.hidden; }
    function set(open) { btn.setAttribute("aria-expanded", open ? "true" : "false"); pop.hidden = !open; }
    function open() {
      set(true);
      if (focusIn) { var f = pop.querySelector("select, input") || pop.querySelector(".icon-btn"); (f || pop).focus(); }
    }
    function close(refocus) { set(false); if (refocus) { btn.focus(); } }
    btn.hidden = false; set(false);
    btn.addEventListener("click", function () { if (isOpen()) { close(false); } else { open(); } });
    pop.querySelectorAll("[data-popover-close]").forEach(function (c) { c.addEventListener("click", function () { close(true); }); });
    pops.push({ btn: btn, pop: pop, isOpen: isOpen, open: open, close: close });
  }

  doc.querySelectorAll("[data-popover]").forEach(make);

  doc.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") { return; }
    pops.forEach(function (p) {
      // an inner layer (the forget confirmation, the sync device menu) takes the first Escape
      if (p.isOpen() && !p.pop.querySelector(".reset-panel:not([hidden]), .sync-menu:not([hidden])")) { p.close(true); }
    });
  });
  doc.addEventListener("pointerdown", function (e) {
    pops.forEach(function (p) {
      if (p.isOpen() && !p.pop.contains(e.target) && !p.btn.contains(e.target)) { p.close(false); }
    });
  });

  window.SGPopover = { open: function (btnId) { pops.forEach(function (p) { if (p.btn.id === btnId && !p.isOpen()) { p.open(); } }); } };
})();
