// DOM-free key matching for "Ctrl+Enter sends" in the message boxes (Task 62; tests/web/js/sendkey.test.js). compose.js wires it.
(function (root) {
  "use strict";

  // Ctrl+Enter, or Cmd+Enter on macOS (metaKey). Not while an IME composition is open (Enter confirms the candidate), not with Alt,
  // and not a held-down key repeat (one chord sends once).
  function isSendChord(ev) {
    if (!ev || ev.key !== "Enter") { return false; }
    if (ev.isComposing || ev.keyCode === 229 || ev.repeat || ev.altKey) { return false; }
    return !!(ev.ctrlKey || ev.metaKey);
  }

  function isMac(platform) { return /mac|iphone|ipad|ipod/i.test(String(platform || "")); }

  // The tooltip / description for the Send button; its accessible name stays "Send ...".
  function hint(platform) { return "Send (" + (isMac(platform) ? "Cmd" : "Ctrl") + "+Enter)"; }

  var api = { isSendChord: isSendChord, isMac: isMac, hint: hint };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGSendKey = api; }
})(this);
