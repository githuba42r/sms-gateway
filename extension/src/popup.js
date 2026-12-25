(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var C = window.SGClient, N = window.SGNames, S = window.SGSend, clean = window.smsgwSanitize || String, current = null, cfg = {}, more = null, nameOf = function () { return ""; }, book = [], devices = [];

  function say(msg, ok) { var s = $("status"); s.textContent = msg || ""; s.hidden = !msg; s.className = ok ? "ok" : ""; }
  function show(name) {
    ["send", "list", "thread", "signin"].forEach(function (v) { $("view-" + v).hidden = v !== name; });
    $("tab-send").classList.toggle("on", name === "send");
    $("tab-list").classList.toggle("on", name !== "send");
    say("");
  }
  // A 401 means the token was revoked or is wrong: forget it (keep the server) and offer sign-in again. A token whose browser
  // key no longer matches (key_proof_required/invalid) was already dropped by client.call: say why. A clock off by more than
  // 5 minutes (key_proof_skew) and an allow-list 403 keep the token and only show the message.
  function fail(e) {
    if (e && e.kind === "auth") { C.clearToken().then(function () { cfg.token = ""; show("signin"); say("Your session ended. Sign in again."); $("signin").focus(); }); return; }
    if (e && e.kind === "rebind") { cfg.token = ""; show("signin"); say(e.message); $("signin").focus(); return; }
    say(e && e.message ? e.message : "Something went wrong.");
  }
  function web(path) { (window.browser || window.chrome).tabs.create({ url: cfg.server + path }); window.close(); }
  function when(ms) { return new Date(ms).toLocaleString([], { dateStyle: "short", timeStyle: "short" }); }

  async function ready() {
    cfg = await C.load();
    if (!cfg.token) { show("signin"); return false; }
    if (!cfg.server || !(await C.hasAccess(cfg.server))) {
      say("Set the server and token in settings first."); return false;
    }
    return true;
  }

  async function doSend(to, text, after, opts) {
    if (!(await ready())) { return; }
    try {
      var r = await C.send(to, text, opts);
      say("Queued for sending.", true);
      after && after(r);
    } catch (e) { fail(e); }
  }

  // Contact names are a nicety: once per popup, and any failure (offline, token without read scope) just leaves numbers.
  var namesLoaded = null;
  function loadNames() {
    if (!namesLoaded) { namesLoaded = C.contacts().then(function (cs) { book = cs; nameOf = N.index(cs); }, function () { /* numbers only */ }); }
    return namesLoaded;
  }

  async function loadList() {
    show("list");
    if (!(await ready())) { return; }
    try {
      var got = await Promise.all([C.conversations(), loadNames()]), d = got[0], ul = $("convs");
      ul.textContent = "";
      d.conversations.forEach(function (c) {
        var li = document.createElement("li"), b = document.createElement("button"), a = document.createElement("span"), t = document.createElement("small"),
            l = N.label(nameOf(c.address), c.address), num = document.createElement("small");
        a.textContent = clean(l.title); if (l.subtitle) { num.textContent = clean(l.subtitle); a.append(num); }
        t.textContent = when(c.last_ts_ms) + " (" + c.count + ")";
        b.append(a, t); b.onclick = function () { openThread(c.address); };
        li.append(b); ul.append(li);
      });
      if (!d.conversations.length) { say("No conversations yet.", true); }
    } catch (e) { fail(e); }
  }

  function bubble(m) {
    var li = document.createElement("li"), s = document.createElement("small");
    li.className = m.direction; li.textContent = clean(C.messageText(m));
    s.textContent = when(m.ts_ms) + (m.state ? " \u00b7 " + m.state : ""); li.append(s);
    return li;
  }

  // The server returns each page newest first (order=desc); draw it oldest to newest.
  function drawPage(list, prepend) {
    var ol = $("msgs"), frag = document.createDocumentFragment();
    list.slice().reverse().forEach(function (m) { frag.append(bubble(m)); });
    if (prepend) { ol.prepend(frag); } else { ol.textContent = ""; ol.append(frag); }
  }
  function setMore(cursor) { more = cursor || null; $("load-earlier").hidden = !more; }

  async function openThread(address) {
    current = address; show("thread"); $("thread-title").textContent = clean(address); $("thread-number").textContent = ""; setMore(null);
    try {
      var got = await Promise.all([C.messages(address, 50), loadNames()]), d = got[0], ol = $("msgs"), l = N.label(nameOf(address), address);
      $("thread-title").textContent = clean(l.title); $("thread-number").textContent = clean(l.subtitle);
      drawPage(d.messages, false); setMore(d.next_cursor);
      ol.scrollTop = ol.scrollHeight;
    } catch (e) { fail(e); }
  }

  var loadEarlier = C.inflight(async function () {
    if (!more) { return; }
    var btn = $("load-earlier"), ol = $("msgs");
    btn.setAttribute("aria-busy", "true"); btn.disabled = true;
    try {
      var d = await C.messages(current, 50, more), h = ol.scrollHeight;
      drawPage(d.messages, true); setMore(d.next_cursor);
      ol.scrollTop += ol.scrollHeight - h;
    } catch (e) { fail(e); }
    finally { btn.removeAttribute("aria-busy"); btn.disabled = false; }
  });

  // One send at a time per button: a second press (click, Enter, Ctrl+Enter) while a send is pending is ignored.
  function guarded(btn, fn) {
    var run = C.inflight(async function () {
      btn.disabled = true; btn.setAttribute("aria-busy", "true");
      try { await fn(); } finally { btn.disabled = false; btn.removeAttribute("aria-busy"); }
    });
    btn.onclick = run;
    return run;
  }

  $("tab-send").onclick = function () { show("send"); };
  $("tab-list").onclick = loadList;
  function openTab(page) { (window.browser || window.chrome).tabs.create({ url: (window.browser || window.chrome).runtime.getURL("src/" + page) }); window.close(); }
  $("signin").onclick = function () { openTab("signin.html"); };
  $("use-token").onclick = function (e) { e.preventDefault(); (window.browser || window.chrome).runtime.openOptionsPage(); window.close(); };
  $("open-opts").onclick = function () { (window.browser || window.chrome).runtime.openOptionsPage(); window.close(); };
  $("open-web").onclick = async function () { if (await ready()) { web("/"); } };
  $("open-thread").onclick = function () { if (!current) { return; } web("/conversation/" + encodeURIComponent(current)); };
  $("back").onclick = loadList;
  var sendNow = guarded($("send"), function () {
    return doSend($("to").value.trim(), $("text").value, function () { $("text").value = ""; }, S.sendOptions({ deviceId: $("dev").value, sim: $("sim").value }));
  });

  // ---- Send tab: contact suggestions under the To field, and Advanced (device, SIM) when there is something to choose ----
  function fill(sel, rows) { sel.textContent = ""; rows.forEach(function (r) { var o = document.createElement("option"); o.value = r.value; o.textContent = clean(r.label); sel.append(o); }); }
  function drawSims() {
    var d = devices.filter(function (x) { return x.id === ($("dev").value || S.deviceChoices(devices).defaultId); })[0], rows = S.simChoices(d);
    fill($("sim"), rows); $("sim-row").hidden = !rows.length;
  }
  async function loadAdvanced() {
    try {
      devices = (await C.devices()).devices || [];
      var ch = S.deviceChoices(devices);
      // value "" = the account's default phone (the server decides); a picked phone is sent as device_id.
      fill($("dev"), [{ value: "", label: "Default phone" }].concat(ch.devices.map(function (d) { return { value: d.id, label: d.label }; })));
      $("dev-row").hidden = !ch.showDevice; drawSims(); $("adv").hidden = !S.hasAdvanced(devices);
    } catch (e) { /* the advanced choices are optional */ }
  }
  $("dev").onchange = drawSims;

  var sugg = [], active = -1;
  function closeSuggest() { $("suggest").hidden = true; $("to").setAttribute("aria-expanded", "false"); active = -1; }
  function pick(i) { if (sugg[i]) { $("to").value = sugg[i].number; closeSuggest(); $("text").focus(); } }
  function drawSuggest() {
    var ul = $("suggest"); ul.textContent = "";
    sugg.forEach(function (s, i) {
      var li = document.createElement("li"), b = document.createElement("button"), n = document.createElement("span"), m = document.createElement("small");
      b.type = "button"; b.setAttribute("role", "option"); b.setAttribute("aria-selected", i === active ? "true" : "false");
      n.textContent = clean(s.name); m.textContent = clean(s.number + (s.label ? " (" + s.label + ")" : ""));
      b.append(n, m); b.onclick = function () { pick(i); }; li.append(b); ul.append(li);
    });
    ul.hidden = !sugg.length; $("to").setAttribute("aria-expanded", sugg.length ? "true" : "false");
  }
  $("to").addEventListener("input", async function () {
    await loadNames();
    sugg = S.suggest(book, $("to").value, 6); active = -1; drawSuggest();
  });
  $("to").addEventListener("keydown", function (e) {
    if (!sugg.length || $("suggest").hidden) { return; }
    if (e.key === "ArrowDown") { e.preventDefault(); active = (active + 1) % sugg.length; drawSuggest(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); active = (active - 1 + sugg.length) % sugg.length; drawSuggest(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); pick(active); }
    else if (e.key === "Escape") { e.preventDefault(); closeSuggest(); }
  });
  $("to").addEventListener("blur", function () { setTimeout(closeSuggest, 150); });
  var replyNow = guarded($("reply-send"), function () {
    return doSend(current, $("reply").value, function () { $("reply").value = ""; setTimeout(function () { openThread(current); }, 800); });
  });
  $("load-earlier").onclick = loadEarlier;
  // Ctrl+Enter (or Cmd+Enter) sends from either box; the same guard drops a double chord.
  function chord(id, run) {
    $(id).addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!e.repeat) { run(); } }
    });
  }
  chord("text", sendNow); chord("reply", replyNow);

  // A number picked from the page's context menu arrives through storage (background.js).
  (window.browser || window.chrome).storage.session.get("prefill", function (v) {
    if (v && v.prefill) { $("to").value = v.prefill; (window.browser || window.chrome).storage.session.remove("prefill"); }
    ready().then(function (ok) { if (ok) { loadAdvanced(); loadNames(); } });
  });
})();
