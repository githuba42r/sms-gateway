// Step 5 of /admin/auth: the three alternatives are a choice group, one shown at a time (the picker table's links choose).
// Deep links to #alt-local, #alt-proxy, #alt-localhost and anything inside them (for example #alt-proxy-nginx) show the
// alternative that holds the element. Hash logic is wizard.js (DOM-free, node-tested). Without JavaScript all three stay listed.
(function () {
  "use strict";
  var W = window.SGWizard;
  var group = document.getElementById("alt-choices");
  if (!W || !group) { return; }
  var alts = Array.prototype.slice.call(group.querySelectorAll(":scope > .alt-choice"));
  if (alts.length < 2) { return; }
  var ids = alts.map(function (a) {
    return { ids: [a.id].concat(Array.prototype.map.call(a.querySelectorAll("[id]"), function (e) { return e.id; })) };
  });
  var links = alts.map(function (a) { return document.querySelector('#csp-picker a[href="#' + a.id + '"]'); });
  var reduced = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  function show(i) {
    alts.forEach(function (a, j) {
      a.hidden = j !== i;
      if (links[j]) {
        if (j === i) { links[j].setAttribute("aria-current", "true"); } else { links[j].removeAttribute("aria-current"); }
        links[j].parentNode.parentNode.classList.toggle("is-chosen", j === i);
      }
    });
  }

  // only an element id counts (#step-N belongs to the wizard); target is the element to scroll to
  function fromHash() {
    var p = W.parseHash(location.hash, ids);
    return p.target ? p : null;
  }
  function go(scroll) {
    var p = fromHash();
    if (!p) { return; }
    show(p.step);
    if (scroll) {
      var t = document.getElementById(p.target);
      if (t && t.scrollIntoView) { t.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" }); }
    }
  }

  var first = fromHash();
  show(first ? first.step : 0);
  if (first) { go(true); }
  window.addEventListener("hashchange", function () { go(true); });
  // choosing the alternative that is already in the address bar fires no hashchange: handle the click as well
  links.forEach(function (a, i) { if (a) { a.addEventListener("click", function () { show(i); }); } });
})();
