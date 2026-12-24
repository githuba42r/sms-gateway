// DOM-free view-model for the setup indicators (settings hub cards, settings tabs, Users page chips).
// Maps GET /api/v1/admin/setup-status items to a CSS class, an icon and a label. The state is never carried by colour
// alone: every state has its own icon shape, a text label and an accessible name.
// Runs under node (tests/web/js/setupstatus.test.js) and in the browser (window.SGSetupStatus).
(function (root) {
  "use strict";

  // sprite icon names (templates/_icons.html): a different SHAPE per state, never colour alone
  var TICK = "circle-check", CROSS = "circle-x", DIAMOND = "circle-dashed", UNKNOWN = "info";

  function view(item) {
    var kind = item && item.kind, state = item && item.state, v;
    if (state === "complete" && (kind === "required" || kind === "optional" || kind === "info")) {
      v = { cls: "is-complete", icon: TICK, label: kind === "optional" ? "Complete (optional)" : "Complete" };
    } else if (state === "todo" && kind === "required") {
      v = { cls: "is-todo", icon: CROSS, label: "Needs setup" };
    } else if (state === "todo" && kind === "optional") {
      v = { cls: "is-optional", icon: DIAMOND, label: "Optional" };
    } else {
      v = { cls: "is-unknown", icon: UNKNOWN, label: "Unknown" };
    }
    v.aria = v.label;
    return v;
  }

  // An icon next to its own visible label is decorative (a screen reader would read "Complete Complete"); on its own
  // (tabs, chips) it carries the label.
  function iconAria(v, labelVisible) { return labelVisible ? { hidden: true, label: null } : { hidden: false, label: v.aria }; }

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

  // Only required items are counted: informational ones (admin, local sign-in) are always complete and optional ones
  // are never "still to do".
  function summary(items) {
    var req = (items || []).filter(function (i) { return i && i.kind === "required"; });
    var done = req.filter(function (i) { return i.state === "complete"; }).length;
    var todo = req.length - done;
    return { requiredTodo: todo, requiredTotal: req.length, requiredDone: done,
             text: todo ? done + " of " + req.length + " required steps complete" : "All required setup is complete" };
  }

  var api = { view: view, iconAria: iconAria, byId: byId, card: card, summary: summary, safeHref: safeHref };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGSetupStatus = api; }
})(this);
