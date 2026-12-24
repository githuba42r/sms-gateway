// DOM-free view-model for the setup indicators (settings hub cards, settings tabs, Users page chips).
// Maps GET /api/v1/admin/setup-status items to a CSS class, an icon and a label. The state is never carried by colour
// alone: every state has its own icon shape, a text label and an accessible name.
// Runs under node (tests/web/js/setupstatus.test.js) and in the browser (window.SGSetupStatus).
(function (root) {
  "use strict";

  var TICK = "✓", CROSS = "✗", DIAMOND = "◇";

  function view(item) {
    var kind = item && item.kind, state = item && item.state, v;
    if (state === "complete" && (kind === "required" || kind === "optional")) {
      v = { cls: "is-complete", icon: TICK, label: kind === "optional" ? "Complete (optional)" : "Complete" };
    } else if (state === "todo" && kind === "required") {
      v = { cls: "is-todo", icon: CROSS, label: "Needs setup" };
    } else if (state === "todo" && kind === "optional") {
      v = { cls: "is-optional", icon: DIAMOND, label: "Optional" };
    } else {
      v = { cls: "is-unknown", icon: "?", label: "Unknown" };
    }
    v.aria = v.label;
    v.cardAria = (item && item.title ? item.title : "Setup item") + ": " + v.label;
    return v;
  }

  function byId(payload) {
    var out = {};
    ((payload && payload.items) || []).forEach(function (i) { if (i && typeof i.id === "string") { out[i.id] = i; } });
    return out;
  }

  // Only same-site absolute paths may become links.
  function safeHref(h) { return typeof h === "string" && /^\/(?!\/)[A-Za-z0-9\/_.#?=&-]*$/.test(h) ? h : null; }

  function card(item) {
    var v = view(item);
    return { id: item.id, title: String(item.title || ""), detail: String(item.detail || ""), href: safeHref(item.href), view: v };
  }

  function summary(items) {
    var req = (items || []).filter(function (i) { return i && i.kind === "required"; });
    var todo = req.filter(function (i) { return i.state !== "complete"; }).length;
    return { requiredTodo: todo, requiredTotal: req.length,
             text: todo ? todo + " of " + req.length + " required setup steps still to do" : "All required setup is complete" };
  }

  var api = { view: view, byId: byId, card: card, summary: summary, safeHref: safeHref };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGSetupStatus = api; }
})(this);
