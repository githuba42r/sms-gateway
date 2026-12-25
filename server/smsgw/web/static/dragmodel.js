// DOM-free model of drag-a-conversation-to-the-trash (Task 60; tests/web/js/dragmodel.test.js): what the drag carries, when a row may
// be dragged / dropped on, the hit test of the trash zone and the drag states with their screen-reader announcements. A drop only ever
// OPENS the delete confirm ("confirm" below); nothing is deleted by a drop. conversations.js is the DOM glue.
(function (root) {
  "use strict";

  // The ONLY data type a drag carries, and its value is an opaque key (never the phone number, and no text/plain or text/uri-list).
  var MIME = "application/x-smsgw-conversation";
  var ZONE_LABEL = "Delete all messages in a conversation (drop a conversation here)";
  var SAY = {
    start: "Dragging a conversation. Drop it on the trash to delete all its messages, or press Escape to cancel. Keyboard and touch users: use the conversation's actions menu.",
    over: "Drop to delete all messages in this conversation. You will be asked to confirm.",
    overBlocked: "This conversation has no messages to delete.",
    leave: "Drag over the trash to delete all messages.",
    drop: "Dropped. Confirm the delete in the dialog, or cancel.",
    cancel: "Drag cancelled. Nothing was deleted."
  };

  // Opaque keys for the rows: key <-> address, kept in page memory only. The same address keeps its key across list redraws.
  function createKeys() {
    var byAddr = Object.create(null), byKey = Object.create(null), n = 0;
    return {
      keyFor: function (address) {
        if (!byAddr[address]) { n += 1; byAddr[address] = "c" + n; byKey[byAddr[address]] = address; }
        return byAddr[address];
      },
      addressFor: function (key) { return key && byKey[key] !== undefined ? byKey[key] : null; },
      prune: function (addresses) {
        var keep = Object.create(null);
        addresses.forEach(function (a) { keep[a] = true; });
        Object.keys(byAddr).forEach(function (a) { if (!keep[a]) { delete byKey[byAddr[a]]; delete byAddr[a]; } });
      }
    };
  }

  // Rows are draggable only with a mouse-like pointer: on a touch screen a long press must keep opening the menu.
  function dragCapable(env) { return !!(env && env.hover && env.finePointer); }
  // May this press start a drag? Not from a button (the "more" button), and not while a confirm is open.
  function canStart(info) { return !!info && !info.onControl && !info.confirmOpen; }
  // Can this conversation be emptied (is there anything to delete)?
  function canDelete(conv) { return !!conv && conv.count > 0; }

  function payload(key) { return { type: MIME, data: String(key) }; }
  function hasType(types) {
    if (!types) { return false; }
    if (typeof types.contains === "function") { return types.contains(MIME); }
    return Array.prototype.indexOf.call(types, MIME) >= 0;
  }
  // Does a drag carry one of ours (so the trash zone may accept it)?
  function acceptsDrop(types) { return hasType(types); }
  function readKey(types, getData) { return hasType(types) ? (getData(MIME) || null) : null; }

  // Is the point inside the rect {left, top, right, bottom} (grown by `slop` px)?
  function hit(rect, x, y, slop) {
    var s = slop || 0;
    return !!rect && x >= rect.left - s && x <= rect.right + s && y >= rect.top - s && y <= rect.bottom + s;
  }

  // The drag state machine. state: {phase: "idle" | "drag" | "over", key, ok} -> step(state, ev) = {state, announce, confirm, zone}.
  //   ev: {type: "start", key, ok} | {type: "enter"} | {type: "leave"} | {type: "drop"} | {type: "cancel"} | {type: "end", dropped}
  //   ok = the dragged conversation has something to delete. `confirm` is the key to open the confirm for (only on a drop on the zone
  //   while it is enabled); `zone` is whether the trash zone is shown; announce is the aria-live text or "".
  var IDLE = { phase: "idle", key: null, ok: false };
  function step(state, ev) {
    var s = state || IDLE, out = { state: s, announce: "", confirm: null, zone: s.phase !== "idle" };
    switch (ev.type) {
      case "start":
        out.state = { phase: "drag", key: ev.key, ok: !!ev.ok }; out.announce = SAY.start; out.zone = true; break;
      case "enter":
        if (s.phase === "idle") { break; }
        out.state = { phase: "over", key: s.key, ok: s.ok }; out.announce = s.ok ? SAY.over : SAY.overBlocked; break;
      case "leave":
        if (s.phase !== "over") { break; }
        out.state = { phase: "drag", key: s.key, ok: s.ok }; out.announce = SAY.leave; break;
      case "drop":
        if (s.phase === "over" && s.ok && s.key) { out.confirm = s.key; out.announce = SAY.drop; }
        else if (s.phase !== "idle") { out.announce = SAY.cancel; }
        out.state = IDLE; out.zone = false; break;
      case "cancel":
        if (s.phase !== "idle") { out.announce = SAY.cancel; }
        out.state = IDLE; out.zone = false; break;
      case "end":       // dragend: a drop already went through "drop"; anything else (Escape, released elsewhere) is a cancel
        if (s.phase !== "idle" && !ev.dropped) { out.announce = SAY.cancel; }
        out.state = IDLE; out.zone = false; break;
      default: break;
    }
    return out;
  }

  var api = { MIME: MIME, ZONE_LABEL: ZONE_LABEL, SAY: SAY, IDLE: IDLE, createKeys: createKeys, dragCapable: dragCapable, canStart: canStart,
              canDelete: canDelete, payload: payload, acceptsDrop: acceptsDrop, readKey: readKey, hit: hit, step: step };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGDrag = api; }
})(this);
