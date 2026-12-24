// DOM-free state for the reverse-proxy tabs on /admin/auth (step 5, alternative 2): which tab is selected, keyboard
// navigation, location.hash parsing. Runs under node (tests/web/js/proxytabs.test.js) and in the browser (window.SGProxyTabs).
(function (root) {
  "use strict";

  var TABS = [
    { id: "nginx", label: "nginx" },
    { id: "caddy", label: "Caddy" },
    { id: "local", label: "Local test proxy" },
    { id: "header", label: "Header-only reference" }
  ];
  var SECTION = "alt-proxy";

  function ids() { return TABS.map(function (t) { return t.id; }); }
  function known(id) { return ids().indexOf(id) !== -1; }
  function panelId(id) { return SECTION + "-" + id; }
  function tabId(id) { return "tab-proxy-" + id; }
  function hashFor(id) { return "#" + panelId(id); }

  // "#alt-proxy" is the section; "#alt-proxy-<tab>" a tab; everything else is somebody else's anchor.
  function parseHash(hash) {
    var out = { inSection: false, tab: null };
    if (typeof hash !== "string") { return out; }
    if (hash === "#" + SECTION) { out.inSection = true; return out; }
    var prefix = "#" + SECTION + "-";
    if (hash.indexOf(prefix) === 0 && known(hash.slice(prefix.length))) {
      out.inSection = true; out.tab = hash.slice(prefix.length);
    }
    return out;
  }

  // A tab named in the hash wins; otherwise the one used last in this page view; otherwise the first.
  function initialTab(hash, last) {
    var p = parseHash(hash);
    if (p.tab) { return p.tab; }
    return known(last) ? last : TABS[0].id;
  }

  // Left/Right wrap around, Home/End jump; any other key is not ours (null).
  function nextTab(current, key) {
    var i = ids().indexOf(current), n = TABS.length;
    if (i === -1) { return null; }
    if (key === "ArrowRight") { return TABS[(i + 1) % n].id; }
    if (key === "ArrowLeft") { return TABS[(i + n - 1) % n].id; }
    if (key === "Home") { return TABS[0].id; }
    if (key === "End") { return TABS[n - 1].id; }
    return null;
  }

  // What the DOM layer applies: aria-selected, roving tabindex, panel visibility.
  function viewModel(selected) {
    var sel = known(selected) ? selected : TABS[0].id;
    return TABS.map(function (t) {
      var on = t.id === sel;
      return { id: t.id, label: t.label, selected: on, tabindex: on ? 0 : -1, panelHidden: !on };
    });
  }

  var api = { TABS: TABS, panelId: panelId, tabId: tabId, hashFor: hashFor, parseHash: parseHash, initialTab: initialTab,
              nextTab: nextTab, viewModel: viewModel };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGProxyTabs = api; }
})(this);
