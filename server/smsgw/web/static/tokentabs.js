// DOM-free model of the API tokens page tabs (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §6.5): "API tokens" (the
// create form + kind=api) and "Extension tokens" (kind=extension, revoke only). Runs under node (tests/web/js/tokentabs.test.js) and
// in the browser (window.SGTokenTabs).
(function (root) {
  "use strict";
  var TABS = [{ id: "api", label: "API tokens" }, { id: "extension", label: "Extension tokens" }];
  var STORE_KEY = "smsgw.tokens.tab";

  function known(id) { return id === "api" || id === "extension"; }
  function tabId(id) { return "tab-tokens-" + id; }
  function panelId(id) { return "panel-tokens-" + id; }
  function initialTab(saved) { return known(saved) ? saved : "api"; }

  // Left/Right wrap around, Home/End jump; any other key is not ours (null).
  function nextTab(current, key) {
    var i = current === "extension" ? 1 : current === "api" ? 0 : -1;
    if (i === -1) { return null; }
    if (key === "ArrowRight" || key === "ArrowLeft") { return TABS[1 - i].id; }
    if (key === "Home") { return TABS[0].id; }
    if (key === "End") { return TABS[1].id; }
    return null;
  }

  function viewModel(selected) {
    var sel = known(selected) ? selected : "api";
    return TABS.map(function (t) {
      var on = t.id === sel;
      return { id: t.id, label: t.label, selected: on, tabindex: on ? 0 : -1, panelHidden: !on };
    });
  }

  // Live tokens of one kind (a revoked token is gone for good: neither tab lists it). A row without `kind` is an api token.
  function rows(tokens, kind) {
    return (tokens || []).filter(function (t) { return t && !t.revoked && (t.kind || "api") === kind; });
  }

  // The badge of an extension row: every extension token is tied to the browser that registered it.
  function badge(t) {
    if (!t || !t.bound) { return null; }
    var key = String(t.key_thumbprint || "").slice(0, 8);
    return { text: "Tied to a browser", detail: key ? "key " + key : "" };
  }

  // localStorage is a per-viewer convenience only: blocked or throwing storage simply means "the first tab".
  function load(storage) {
    try { return initialTab(storage && storage.getItem(STORE_KEY)); } catch (e) { return "api"; }
  }
  function save(storage, id) {
    try { if (storage && known(id)) { storage.setItem(STORE_KEY, id); } } catch (e) { /* not remembered */ }
  }

  var api = { TABS: TABS, STORE_KEY: STORE_KEY, tabId: tabId, panelId: panelId, initialTab: initialTab, nextTab: nextTab,
              viewModel: viewModel, rows: rows, badge: badge, load: load, save: save };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGTokenTabs = api; }
})(this);
