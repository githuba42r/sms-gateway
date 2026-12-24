(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var C = window.SGClient, current = null, cfg = {};

  function say(msg, ok) { var s = $("status"); s.textContent = msg || ""; s.hidden = !msg; s.className = ok ? "ok" : ""; }
  function show(name) {
    ["send", "list", "thread"].forEach(function (v) { $("view-" + v).hidden = v !== name; });
    $("tab-send").classList.toggle("on", name === "send");
    $("tab-list").classList.toggle("on", name !== "send");
    say("");
  }
  function fail(e) { say(e && e.message ? e.message : "Something went wrong."); }
  function web(path) { (window.browser || window.chrome).tabs.create({ url: cfg.server + path }); window.close(); }
  function when(ms) { return new Date(ms).toLocaleString([], { dateStyle: "short", timeStyle: "short" }); }

  async function ready() {
    cfg = await C.load();
    if (!cfg.server || !cfg.token || !(await C.hasAccess(cfg.server))) {
      say("Set the server and token in settings first."); return false;
    }
    return true;
  }

  async function doSend(to, text, after) {
    if (!(await ready())) { return; }
    try {
      var r = await C.send(to, text);
      say("Queued for sending.", true);
      after && after(r);
    } catch (e) { fail(e); }
  }

  async function loadList() {
    show("list");
    if (!(await ready())) { return; }
    try {
      var d = await C.conversations(), ul = $("convs");
      ul.textContent = "";
      d.conversations.forEach(function (c) {
        var li = document.createElement("li"), b = document.createElement("button"), a = document.createElement("span"), t = document.createElement("small");
        a.textContent = c.address; t.textContent = when(c.last_ts_ms) + " (" + c.count + ")";
        b.append(a, t); b.onclick = function () { openThread(c.address); };
        li.append(b); ul.append(li);
      });
      if (!d.conversations.length) { say("No conversations yet.", true); }
    } catch (e) { fail(e); }
  }

  async function openThread(address) {
    current = address; show("thread"); $("thread-title").textContent = address;
    try {
      var d = await C.messages(address, 50), ol = $("msgs");
      ol.textContent = "";
      d.messages.forEach(function (m) {
        var li = document.createElement("li"), s = document.createElement("small");
        li.className = m.direction; li.textContent = m.body;
        s.textContent = when(m.ts_ms) + (m.state ? " · " + m.state : ""); li.append(s); ol.append(li);
      });
      ol.scrollTop = ol.scrollHeight;
    } catch (e) { fail(e); }
  }

  $("tab-send").onclick = function () { show("send"); };
  $("tab-list").onclick = loadList;
  $("open-opts").onclick = function () { (window.browser || window.chrome).runtime.openOptionsPage(); window.close(); };
  $("open-web").onclick = async function () { if (await ready()) { web("/"); } };
  $("open-thread").onclick = function () { web("/conversation/" + encodeURIComponent(current)); };
  $("back").onclick = loadList;
  $("send").onclick = function () {
    doSend($("to").value.trim(), $("text").value, function () { $("text").value = ""; });
  };
  $("reply-send").onclick = function () {
    doSend(current, $("reply").value, function () { $("reply").value = ""; setTimeout(function () { openThread(current); }, 800); });
  };

  // A number picked from the page's context menu arrives through storage (background.js).
  (window.browser || window.chrome).storage.session.get("prefill", function (v) {
    if (v && v.prefill) { $("to").value = v.prefill; (window.browser || window.chrome).storage.session.remove("prefill"); }
    ready().then(function (ok) { if (!ok) { return; } });
  });
})();
