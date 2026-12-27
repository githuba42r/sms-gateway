// Account security: the "Google accounts" card (google-account-linking spec §3.3). Lists the linked Google accounts, links
// another one (the icon link opens /login?link=google, where the same Firebase popup as the login page runs: googlelink.js) and
// unlinks one after the in-page confirmation panel. What is shown and said comes from googlelinksmodel.js (node-tested).
(function () {
  "use strict";
  var SG = window.SG, M = window.SGGoogleLinksModel;
  function byId(id) { return document.getElementById(id); }
  var card = byId("google-accounts");
  if (!card || !M) { return; }
  var me = { role: card.getAttribute("data-role"), hasPassword: card.getAttribute("data-has-password") === "1" };
  var panel = byId("google-reset-panel"), target = null, opener = null;

  function row(r) {
    var meta = r.via + ", " + SG.fmtTime(r.linkedTs) + "; last sign-in: " + (r.lastUsedTs ? SG.fmtTime(r.lastUsedTs) : "not yet");
    var li = SG.el("li", { class: "google-link-row" }, SG.el("strong", { text: r.label }), " ",
                   SG.el("span", { class: "muted", text: meta }));
    if (r.removable) {
      li.appendChild(document.createTextNode(" "));
      li.appendChild(SG.iconButton({ icon: "trash", label: "Unlink the Google account " + r.label, kind: "danger",
                                     attrs: { "data-link-id": r.id }, onclick: function (ev) { ask(r, ev.currentTarget); } }));
    }
    return li;
  }

  function render(data) {
    var v = M.view(data, me), list = byId("google-list");
    SG.clear(list);
    v.rows.forEach(function (r) { list.appendChild(row(r)); });
    byId("google-limit").textContent = String(v.limit);
    byId("google-none").hidden = !v.none;
    byId("google-off").hidden = !v.off;
    byId("google-full").hidden = !v.full;
    byId("google-banner").hidden = !v.banner;
    byId("google-link").hidden = !v.canLink;
  }

  function load() {
    return SG.api("GET", "/api/v1/account/google").then(function (r) {
      if (r.ok && r.data) { render(r.data); }
      else { SG.flash("Could not load the linked Google accounts: " + SG.errorText(r), "error"); }
    });
  }

  function ask(r, btn) {
    target = r; opener = btn;
    byId("google-reset-name").textContent = r.label;
    panel.hidden = false;
    panel.focus();
  }
  function closePanel() {
    panel.hidden = true;
    target = null;
    if (opener && document.body.contains(opener)) { opener.focus(); }
  }
  byId("google-reset-cancel").addEventListener("click", closePanel);
  panel.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { closePanel(); } });
  byId("google-reset-confirm").addEventListener("click", function () {
    if (!target) { return; }
    var btn = byId("google-reset-confirm"), t = target;
    btn.disabled = true;
    SG.setBusy(btn, true, "Unlinking the Google account");
    SG.api("DELETE", "/api/v1/account/google/" + encodeURIComponent(t.id)).then(function (r) {
      btn.disabled = false;
      SG.setBusy(btn, false);
      if (r.ok) {
        panel.hidden = true; target = null;
        // 202: the unlink waits for the emailed link (the account stays linked); otherwise it was applied at once
        window.SGAccount.report(byId("google-status"), r.status === 202 ? window.SGAccount.outcome("google-unlinked", r)
          : { pending: false, kind: "ok", text: "Saved: the Google account " + t.label + " was unlinked." }, SG.flash);
        return load().then(function () { byId("google-list").focus(); });
      }
      closePanel();
      SG.flash(M.errorText(r.data && r.data.error) || SG.errorText(r), "error");
    });
  });

  // back from /login?link=google: say what happened there
  var q = new URLSearchParams(window.location.search);
  if (q.get("google") === "linked") { SG.flash("The Google account was linked. You can now sign in with it.", "ok"); }
  byId("google-list").setAttribute("tabindex", "-1");
  load();
})();
