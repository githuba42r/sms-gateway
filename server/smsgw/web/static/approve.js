// The emailed "confirm a change to your account" page (/approve/<token>): the user's own change (name, username, password,
// two-factor on / off, local password removed, Google account unlinked) waits here for approval. Opening it changes nothing: the
// token is POSTed to read the change (POST /api/v1/account/approve/info), then only when a button is pressed
// (POST /api/v1/account/approve). Turning two-factor on answers with the recovery codes, shown once.
(function () {
  "use strict";
  var SG = window.SG, M = window.SGAccount;
  function byId(id) { return document.getElementById(id); }
  var token = byId("link-box").getAttribute("data-token"), info = null;
  var API = "/api/v1/account/approve";
  function post(path, body) { var b = { token: token }; Object.keys(body || {}).forEach(function (k) { b[k] = body[k]; }); return SG.api("POST", API + path, b); }
  function show(id) {
    ["ap-loading", "ap-invalid", "ap-review", "ap-done"].forEach(function (x) { byId(x).hidden = x !== id; });
  }
  function done(text, codes) {
    show("ap-done");
    byId("ap-done-text").textContent = text;
    byId("ap-done-text").focus();
    if (codes) { byId("codes").textContent = codes.join("\n"); byId("codes-box").hidden = false; }
    try { window.history.replaceState(null, "", "/login"); } catch (e) { /* the one-time URL just stays */ }
  }
  function busy(b, on, label) { b.disabled = on; SG.setBusy(b, on, label); }
  function gone(res) { return res.status === 400 && res.data && res.data.error === "invalid_or_expired"; }
  function say(id, res) { byId(id).textContent = M.errorMessage("approve", res); }

  function render(d) {
    info = d;
    byId("ap-summary").textContent = SG.clean(d.summary);
    byId("ap-name").textContent = SG.clean(d.username);
    var list = SG.clear(byId("ap-fields"));
    (d.fields || []).forEach(function (f) {
      list.appendChild(SG.el("li", { text: SG.clean(f.field.charAt(0).toUpperCase() + f.field.slice(1)) + ": " +
                                           SG.clean(f.from || "(none)") + " \u2192 " + SG.clean(f.to || "(none)") }));
    });
    if (d.google) { list.appendChild(SG.el("li", { text: "Google account: " + SG.clean(d.google) })); }
    list.hidden = !list.children.length;
    byId("ap-expiry").textContent = "This change is dropped on " + SG.fmtTime(d.expires_ts, false) + ".";
    var p = byId("ap-problem");
    p.hidden = !d.problem;
    p.textContent = d.problem ? M.errorMessage("approve", { status: 409, data: d.problem }) : "";
    byId("ap-approve").hidden = !!d.problem;
    show("ap-review");
  }

  post("/info").then(function (res) { if (res.ok) { render(res.data); } else { show("ap-invalid"); } });

  byId("ap-decline").addEventListener("click", function (ev) {
    var b = ev.currentTarget;
    busy(b, true, "Declining the change");
    post("", { decision: "decline" }).then(function (res) {
      busy(b, false);
      if (gone(res)) { return show("ap-invalid"); }
      if (!res.ok) { return say("ap-error", res); }
      done("Declined: nothing was changed.");
    });
  });
  byId("ap-approve").addEventListener("click", function (ev) {
    var b = ev.currentTarget;
    busy(b, true, "Approving the change");
    post("", { decision: "approve" }).then(function (res) {
      busy(b, false);
      if (gone(res)) { return show("ap-invalid"); }
      if (!res.ok) { return say("ap-error", res); }
      var codes = res.data && res.data.recovery_codes;
      done("Approved: " + SG.clean(info.summary) + ". The change was applied." +
           (res.data && res.data.signed_out ? " Every other browser signed in to the account was signed out." : ""), codes);
    });
  });
  byId("codes-copy").addEventListener("click", function (ev) { SG.copyText(byId("codes").textContent, ev.currentTarget); });
  byId("codes-done").addEventListener("click", function () { byId("codes").textContent = ""; byId("codes-box").hidden = true; });
})();
