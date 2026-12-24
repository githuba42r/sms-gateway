// DOM layer for the "Copy" controls (see copyblock.js for the logic). Every button with data-copy-target copies the
// exact text of that block. Without JavaScript the buttons stay hidden and the "select the text" hint shows instead.
(function () {
  "use strict";
  var C = window.SGCopyBlock;
  if (!C) { return; }

  Array.prototype.forEach.call(document.querySelectorAll("button[data-copy-target]"), function (btn) {
    var block = document.getElementById(btn.getAttribute("data-copy-target"));
    var msg = document.getElementById(btn.id + "-msg");
    var hint = document.getElementById(btn.id + "-hint");
    if (!block || !msg) { return; }
    btn.hidden = false;
    if (hint) { hint.hidden = true; }
    var timer = null;

    function select() {
      var sel = window.getSelection && window.getSelection();
      if (!sel || !document.createRange) { return; }
      var r = document.createRange();
      r.selectNodeContents(block);
      sel.removeAllRanges();
      sel.addRange(r);
    }

    btn.addEventListener("click", function () {
      var label = btn.getAttribute("data-copy-label") || "text";
      C.copy(C.textOf(block), label, {
        clipboard: navigator.clipboard,
        select: select,
        execCopy: function () { return document.execCommand && document.execCommand("copy"); }
      }).then(function (res) {
        if (!res.ok) { select(); }
        msg.textContent = res.message;
        msg.className = "copymsg " + (res.ok ? "ok" : "muted");
        if (timer) { clearTimeout(timer); }
        timer = setTimeout(function () { msg.textContent = ""; }, C.CLEAR_MS);
      });
    });
  });
})();
