// Paints the setup-status indicators (tick / cross / diamond with an accessible name, plus the is-* class that carries the
// green / red / blue colour) onto every element marked data-setup-id, from ONE request to /api/v1/admin/setup-status.
// The mapping itself is DOM-free and tested in setupstatus.js; the settings hub cards use load() too.
(function () {
  "use strict";
  var SG = window.SG, SS = window.SGSetupStatus;
  var CLASSES = ["is-complete", "is-todo", "is-optional", "is-unknown"];
  var pending = null;

  function load() {
    if (!pending) { pending = SG.api("GET", "/api/v1/admin/setup-status").then(function (r) { return r.ok ? r.data : null; }); }
    return pending;
  }

  function paintIcon(icon, v, labelVisible) {
    var a = SS.iconAria(v, !!labelVisible);
    SG.clear(icon); icon.appendChild(SG.icon(v.icon));
    if (a.hidden) {
      icon.removeAttribute("role"); icon.removeAttribute("aria-label"); icon.setAttribute("aria-hidden", "true");
    } else {
      icon.removeAttribute("aria-hidden"); icon.setAttribute("role", "img"); icon.setAttribute("aria-label", a.label);
    }
  }

  function paintHost(host, item) {
    var v = SS.view(item);
    CLASSES.forEach(function (c) { host.classList.remove(c); });
    host.classList.add(v.cls);
    var icon = host.querySelector(".setup-icon");
    var text = host.querySelector(".setup-text");
    if (icon) { paintIcon(icon, v, !!text); }
    if (text) { text.textContent = v.label; }
  }

  function paintAll(payload) {
    var by = SS.byId(payload);
    Array.prototype.forEach.call(document.querySelectorAll("[data-setup-id]"), function (h) {
      var item = by[h.getAttribute("data-setup-id")];
      if (item) { paintHost(h, item); }
    });
  }

  window.SGSetupIndicators = { load: load, paintIcon: paintIcon };
  if (document.querySelector("[data-setup-id]")) { load().then(function (p) { if (p) { paintAll(p); } }); }
})();
