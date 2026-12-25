// Image lightbox of the Conversations page (spec §5): a modal <dialog> (templates/_mms.html) showing the full image from
// /api/v1/attachments/{id}, previous/next within the thread (buttons and arrow keys), Download, Close (button, Esc, backdrop).
// showModal() makes the rest of the page inert, so focus stays inside; on close focus returns to the image that opened it.
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var dlg = $("lightbox");
  if (!dlg) { window.SGLightbox = { open: function () {} }; return; }
  var img = $("lightbox-img"), pos = $("lightbox-pos"), prev = $("lightbox-prev"), next = $("lightbox-next"),
      down = $("lightbox-download"), closeBtn = $("lightbox-close");
  var list = [], i = 0, opener = null, openerMsg = null;

  function label() { return "Image " + (i + 1) + " of " + list.length; }
  function show() {
    var it = list[i];
    img.src = it.src;
    img.alt = label() + (it.name ? ": " + window.SG.clean(it.name) : "");
    dlg.setAttribute("aria-label", label());
    pos.textContent = (i + 1) + " / " + list.length;
    down.setAttribute("href", it.src);
    var many = list.length > 1;
    prev.hidden = !many; next.hidden = !many;
  }
  function step(d) { if (list.length > 1) { i = (i + d + list.length) % list.length; show(); } }
  function open(items, idx, from) {
    if (!items || !items.length) { return; }
    list = items; i = Math.max(0, Math.min(idx || 0, items.length - 1)); opener = from || document.activeElement;
    var li = opener && opener.closest ? opener.closest("li[data-id]") : null; openerMsg = li ? li.getAttribute("data-id") : null;
    show();
    if (typeof dlg.showModal === "function") { dlg.showModal(); } else { dlg.setAttribute("open", ""); }
    closeBtn.focus();
  }
  function close() { if (dlg.open) { dlg.close(); } }

  prev.addEventListener("click", function () { step(-1); });
  next.addEventListener("click", function () { step(1); });
  closeBtn.addEventListener("click", close);
  function focusables() {
    return Array.prototype.filter.call(dlg.querySelectorAll("button, a[href]"), function (n) { return !n.hidden && !n.disabled; });
  }
  dlg.addEventListener("keydown", function (ev) {
    if (ev.key === "ArrowLeft") { ev.preventDefault(); step(-1); }
    else if (ev.key === "ArrowRight") { ev.preventDefault(); step(1); }
    else if (ev.key === "Tab") {                       // keep Tab inside (some browsers let it reach the browser UI)
      var f = focusables(), first = f[0], last = f[f.length - 1];
      if (!f.length) { return; }
      if (ev.shiftKey && (document.activeElement === first || !dlg.contains(document.activeElement))) { ev.preventDefault(); last.focus(); }
      else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
    }
  });
  dlg.addEventListener("click", function (ev) { if (ev.target === dlg) { close(); } });     // the backdrop
  dlg.addEventListener("close", function () {
    img.removeAttribute("src");
    var back = opener;
    opener = null;
    if (back && document.body.contains(back) && back.focus) { back.focus(); return; }
    // a live refresh replaced the opener: land on its message again instead of <body>
    var again = openerMsg ? document.querySelector('#thread li[data-id="' + openerMsg + '"]') : null;
    if (again && again.focus) { again.focus(); }
  });

  window.SGLightbox = { open: open, close: close };
})();
