// DOM-free logic of the "Copy" controls next to the example configs: what text is copied and how the copy degrades.
// Runs under node (tests/web/js/copyblock.test.js, with stubbed clipboard) and in the browser (window.SGCopyBlock).
(function (root) {
  "use strict";

  var MANUAL_MESSAGE = "Press Ctrl+C / Cmd+C to copy (the text is selected).";
  var CLEAR_MS = 5000;

  // The exact text of the block: no trimming, no re-flowing, placeholders such as sms.example.com stay as written.
  function textOf(node) {
    return node && typeof node.textContent === "string" ? node.textContent : "";
  }

  function doneMessage(label) { return "Copied " + label; }

  // env: { clipboard: navigator.clipboard | undefined, select: fn() selects the block, execCopy: fn() -> boolean }
  // Order: Clipboard API, then select + document.execCommand('copy'), then the manual hint with the text selected.
  function copy(text, label, env) {
    env = env || {};
    function manual() {
      return { ok: false, how: "manual", message: MANUAL_MESSAGE };
    }
    function viaExec() {
      try { if (env.select) { env.select(); } } catch (e) { /* selection is a courtesy */ }
      try {
        if (env.execCopy && env.execCopy()) { return { ok: true, how: "execCommand", message: doneMessage(label) }; }
      } catch (e) { /* blocked */ }
      return manual();
    }
    if (env.clipboard && typeof env.clipboard.writeText === "function") {
      try {
        return Promise.resolve(env.clipboard.writeText(text)).then(
          function () { return { ok: true, how: "clipboard", message: doneMessage(label) }; },
          viaExec);
      } catch (e) { return Promise.resolve(viaExec()); }
    }
    return Promise.resolve(viaExec());
  }

  var api = { MANUAL_MESSAGE: MANUAL_MESSAGE, CLEAR_MS: CLEAR_MS, textOf: textOf, doneMessage: doneMessage, copy: copy };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGCopyBlock = api; }
})(this);
