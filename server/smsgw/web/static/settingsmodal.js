// The Account security page (/account/security) shown in a modal <dialog>. The page's content is fetched as a fragment
// (?fragment=1: the content and the list of its scripts, no header), put into the dialog, and its scripts are run fresh on
// every opening so they bind to the new content. Closing empties the dialog (typed passwords, secrets and recovery codes go
// with it). An iframe is not used: the Content-Security-Policy forbids framing (frame-ancestors 'none').
(function () {
  "use strict";
  var SG = window.SG;
  function byId(id) { return document.getElementById(id); }
  var dlg = byId("settings-dialog"), body = byId("settings-body"), opener = null, runs = 0;
  if (!dlg) { return; }

  function hostHas(src) { return !!document.querySelector('script[src="' + src + '"]'); }
  function runScripts(srcs) {
    runs += 1;
    srcs.forEach(function (src) {
      if (hostHas(src)) { return; }      // already running on this page (the account dialog's)
      var s = document.createElement("script");
      s.async = false;                                                   // inserted scripts keep their order this way
      s.src = src + (src.indexOf("?") >= 0 ? "&" : "?") + "n=" + runs;
      document.body.appendChild(s);
    });
    if (window.SGPwStrength) { window.SGPwStrength.wire(); }
  }
  function close() {
    var codes = body.querySelector("#codes-box");
    if (codes && !codes.hidden) {         // the recovery codes are shown once: never lose them to a stray Escape
      SG.flash("Save your recovery codes first, then press the eye-off button to clear them.", "error");
      return;
    }
    if (dlg.open) { dlg.close(); }
  }
  function open(from) {
    opener = from || opener;
    SG.clear(body);
    body.appendChild(SG.el("p", { class: "muted", text: "Loading the account settings." }));
    if (typeof dlg.showModal === "function") { dlg.showModal(); } else { dlg.setAttribute("open", ""); }
    byId("settings-title").focus();
    window.fetch("/account/security?fragment=1", { credentials: "same-origin", headers: { Accept: "text/html" } })
      .then(function (r) { return r.ok ? r.text() : ""; })
      .then(function (html) {
        var doc = new window.DOMParser().parseFromString(html, "text/html");
        var holder = doc.getElementById("fragment-scripts");
        if (!holder) { SG.clear(body); body.appendChild(SG.el("p", { class: "form-error", text: "The account settings could not be loaded. Sign in again and retry." })); return; }
        var srcs = Array.prototype.map.call(holder.querySelectorAll("script[src]"), function (n) { return n.getAttribute("src"); });
        holder.remove();
        SG.clear(body);
        Array.prototype.slice.call(doc.body.childNodes).forEach(function (n) {
          if (n.nodeName !== "SCRIPT") { body.appendChild(document.importNode(n, true)); }
        });
        runScripts(srcs);
      })
      .catch(function () { SG.clear(body); body.appendChild(SG.el("p", { class: "form-error", text: "Network error: the account settings could not be loaded." })); });
  }
  byId("settings-close").addEventListener("click", close);
  dlg.addEventListener("cancel", function (ev) { ev.preventDefault(); close(); });
  dlg.addEventListener("close", function () { SG.clear(body); if (opener && document.body.contains(opener)) { opener.focus(); } });
  var who = byId("account-open");           // the signed-in name in the header
  if (who && who.tagName === "BUTTON") { who.addEventListener("click", function () { open(who); }); }
  window.SGSettingsModal = { open: open };
})();
