// Login page: the Phone / Password tabs and the phone sign-in panel (spec §4.1). The logic lives in phoneflow.js (DOM-free).
// Loaded only when the server offers phone sign-in (data-phone="1"); without JavaScript the password panel shows as before.
(function () {
  "use strict";
  var SG = window.SG, F = window.SGPhoneFlow;
  if (!F || document.body.dataset.phone !== "1") { return; }
  function byId(id) { return document.getElementById(id); }
  var tablist = byId("login-tabs"), panels = { phone: byId("panel-phone"), password: byId("panel-password") };
  if (!tablist || !panels.phone || !panels.password) { return; }

  // ---- tabs (roving tabindex, automatic activation on arrows; click / Enter / Space focus the panel's first field) ----
  var ORDER = ["phone", "password"], tabs = {};
  ORDER.forEach(function (id) {
    var b = SG.tabButton({ id: "tab-" + id, role: "tab", "aria-controls": "panel-" + id, "class": "tab" },
                         id === "phone" ? "Phone" : "Password");
    tablist.appendChild(b);
    tabs[id] = b;
    panels[id].setAttribute("role", "tabpanel");
    panels[id].setAttribute("aria-labelledby", "tab-" + id);
  });
  function firstField(id) {
    var p = panels[id];
    var el = p.querySelector("form:not([hidden]) input:not([type=hidden]):not([type=checkbox])") ||
             p.querySelector("#phone-wait:not([hidden]) h2, button:not([hidden]):not([disabled])");
    return el;
  }
  function select(id, focus) {
    F.tabsModel(true, id).forEach(function (m) {
      tabs[m.id].setAttribute("aria-selected", m.selected ? "true" : "false");
      tabs[m.id].tabIndex = m.tabindex;
      panels[m.id].hidden = m.panelHidden;
    });
    if (focus === "panel") { var f = firstField(id); if (f) { f.focus(); } }
    else if (focus === "tab") { tabs[id].focus(); }
  }
  ORDER.forEach(function (id) {
    tabs[id].addEventListener("click", function () { select(id, "panel"); });
  });
  tablist.addEventListener("keydown", function (ev) {
    var cur = ORDER.indexOf((ev.target && ev.target.id || "").replace("tab-", ""));
    var next = F.tabKey(ev.key, cur, ORDER.length);
    if (next === null) { return; }
    ev.preventDefault();
    select(ORDER[next], "tab");
  });
  tablist.hidden = false;
  select("phone");

  // ---- phone panel ----
  var form = byId("phone-form"), wait = byId("phone-wait"), result = byId("phone-result"), totpForm = byId("phone-totp-form");
  var lost = byId("phone-lost"), live = byId("phone-live"), resendBtn = byId("phone-resend");
  var emailOffered = false;
  function only(el) {
    [form, wait, result, totpForm, lost].forEach(function (x) { x.hidden = x !== el; });
  }
  function api(method, path, body, headers) {
    var h = {};
    Object.keys(headers || {}).forEach(function (k) { h[k] = headers[k]; });
    if (body !== undefined) { h["Content-Type"] = "application/json"; }
    return fetch(path, { method: method, headers: h, credentials: "same-origin", cache: "no-store",
                         body: body === undefined ? undefined : JSON.stringify(body) }).then(function (r) {
      return r.text().then(function (t) {
        var d = null;
        try { d = t ? JSON.parse(t) : null; } catch (e) { d = null; }
        return { status: r.status, ok: r.ok, data: d, retryAfter: parseInt(r.headers.get("Retry-After") || "0", 10) || 0 };
      });
    }).catch(function () { return { status: 0, ok: false, data: null }; });
  }
  var flow = F.create({
    api: api,
    timers: { set: function (fn, ms) { return window.setTimeout(fn, ms); }, clear: function (id) { window.clearTimeout(id); },
              now: function () { return Date.now(); } },
    ui: {
      busy: function (b) { byId("phone-submit").disabled = !!b; SG.setBusy(byId("phone-submit"), !!b, b ? "Sending the request to your phone" : ""); },
      flash: function (m) { SG.flash(m); },
      announce: function (m) { live.textContent = m || ""; },
      waiting: function (nv) {
        SG.flash("");
        var n = byId("match-number");
        n.textContent = nv.text;
        n.setAttribute("aria-label", nv.label);
        only(wait);
        byId("phone-wait-title").focus();
      },
      tick: function (t) {
        byId("phone-countdown").textContent = t.text;
        byId("phone-resend-in").textContent = t.resendText;
        resendBtn.disabled = t.resendIn > 0;
      },
      outcome: function (kind, msg) {
        byId("phone-result-text").textContent = msg;
        only(result);
        byId("phone-retry").focus();
      },
      totp: function (offered) {
        emailOffered = !!offered;
        SG.flash("");
        only(totpForm);
        totpForm.code.focus();
      },
      totpSent: function () { byId("phone-lost-email").hidden = true; byId("phone-lost-sent").hidden = false; },
      done: function (data) {
        var left = data && data.recovery_codes_remaining;
        if (typeof left === "number") {
          var notice = byId("recovery-notice");       // the same notice as the password flow (its Continue goes to /)
          byId("recovery-left").textContent = String(left);
          panels.phone.appendChild(notice);
          only(null);
          notice.hidden = false;
          return;
        }
        window.location.href = window.SGLoginFlow.landing(document.body.dataset.next, "user");
      },
      backToForm: function () { only(form); }
    }
  });

  form.addEventListener("submit", function (ev) { ev.preventDefault(); flow.start(form.identifier.value, "web"); });
  resendBtn.addEventListener("click", function () { flow.resend(); });
  byId("phone-cancel").addEventListener("click", function () {
    flow.cancel().then(function () { SG.flash("The sign-in request was cancelled."); form.identifier.focus(); });
  });
  byId("phone-use-password").addEventListener("click", function () {
    flow.cancel().then(function () { select("password", "panel"); });
  });
  byId("phone-retry").addEventListener("click", function () { only(form); form.identifier.focus(); });
  totpForm.addEventListener("submit", function (ev) {
    ev.preventDefault();
    flow.submitCode(totpForm.code.value, totpForm.recovery.checked);
  });
  totpForm.recovery.addEventListener("change", function (ev) {
    totpForm.code.setAttribute("inputmode", ev.target.checked ? "text" : "numeric");
    totpForm.code.setAttribute("autocomplete", ev.target.checked ? "off" : "one-time-code");
    totpForm.code.value = "";
  });
  byId("phone-totp-lost").addEventListener("click", function () {
    only(lost);
    byId("phone-lost-email").hidden = !emailOffered;
    byId("phone-lost-send").hidden = !emailOffered;
    byId("phone-lost-noemail").hidden = emailOffered;
    byId("phone-lost-sent").hidden = true;
  });
  byId("phone-lost-send").addEventListener("click", function () { flow.requestEmailRecovery(); });
  byId("phone-lost-back").addEventListener("click", function () { only(totpForm); totpForm.code.focus(); });
})();
