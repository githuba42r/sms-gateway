// DOM layer for the reverse-proxy tabs on /admin/auth. All decisions live in proxytabs.js (DOM-free, node-tested).
// Without this script every panel stays visible one under the other, each with its own heading.
(function () {
  "use strict";
  var T = window.SGProxyTabs;
  var wrap = document.getElementById("proxy-tabs");
  if (!T || !wrap) { return; }

  var panels = {};
  T.TABS.forEach(function (t) { panels[t.id] = document.getElementById(T.panelId(t.id)); });
  if (T.TABS.some(function (t) { return !panels[t.id]; })) { return; }

  var tablist = document.createElement("div");
  tablist.className = "tablist";
  tablist.setAttribute("role", "tablist");
  tablist.setAttribute("aria-label", "Reverse proxy");
  var buttons = {};
  T.TABS.forEach(function (t) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "tab";
    b.id = T.tabId(t.id);
    b.setAttribute("role", "tab");
    b.setAttribute("aria-controls", T.panelId(t.id));
    b.textContent = t.label;
    b.addEventListener("click", function () { choose(t.id, true, false); });
    b.addEventListener("keydown", function (ev) {
      var next = T.nextTab(t.id, ev.key);
      if (next) { ev.preventDefault(); choose(next, true, true); }
    });
    tablist.appendChild(b);
    buttons[t.id] = b;
    var p = panels[t.id];
    p.setAttribute("role", "tabpanel");
    p.setAttribute("aria-labelledby", b.id);
  });
  wrap.insertBefore(tablist, panels[T.TABS[0].id]);
  wrap.classList.add("enhanced");

  var current = null, last = null;

  function apply(id) {
    T.viewModel(id).forEach(function (v) {
      buttons[v.id].setAttribute("aria-selected", v.selected ? "true" : "false");
      buttons[v.id].tabIndex = v.tabindex;
      panels[v.id].hidden = v.panelHidden;
    });
    current = last = id;
  }

  // update: write the choice into the address (no new history entry); focus: move focus to the tab (keyboard use)
  function choose(id, update, focus) {
    apply(id);
    if (focus) { buttons[id].focus(); }
    if (update && window.history && history.replaceState) {
      try { history.replaceState(null, "", T.hashFor(id)); } catch (e) { /* file:// or sandboxed: the tab still switches */ }
    }
  }

  function fromHash(scroll) {
    var p = T.parseHash(location.hash);
    if (!p.inSection) { return; }
    apply(T.initialTab(location.hash, last));
    if (scroll) {
      // the browser could not scroll to a panel that was hidden when the page loaded, and showing one tab changed the layout.
      // Scroll to the TAB BAR (not the panel) so the stepper, step heading and tab bar stay visible together when they fit.
      if (window.SGWizardScroll) { window.SGWizardScroll.toTabs(wrap); }
      else if (wrap.scrollIntoView) { wrap.scrollIntoView({ block: "start" }); }
    }
  }

  apply(T.initialTab(location.hash, null));
  fromHash(true);
  window.addEventListener("hashchange", function () { fromHash(true); });
  // The browser performs its own jump to #alt-proxy-<tab> once the page has loaded, which would land on the panel (tab bar
  // scrolled away). Run our scroll again right after that.
  window.addEventListener("load", function () { setTimeout(function () { fromHash(true); }, 60); });
})();
