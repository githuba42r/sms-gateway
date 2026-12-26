(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var C = window.SGClient, N = window.SGNames, S = window.SGSend, CC = window.SGContactCache, L = window.SGLive, P = window.SGPictures, clean = window.smsgwSanitize || String,
      current = null, cfg = {}, more = null, nameOf = function () { return ""; }, book = [], devices = [], convRows = [], live = null;

  function say(msg, ok) { var s = $("status"); s.textContent = msg || ""; s.hidden = !msg; s.className = ok ? "ok" : ""; }
  function show(name) {
    ["send", "list", "thread", "signin"].forEach(function (v) { $("view-" + v).hidden = v !== name; });
    $("tab-send").classList.toggle("on", name === "send");
    $("tab-list").classList.toggle("on", name !== "send");
    $("refresh-contacts").hidden = name === "signin";
    say("");
  }
  // A 401 means the token was revoked or is wrong: forget it (keep the server) and offer sign-in again. A token whose browser
  // key no longer matches (key_proof_required/invalid) was already dropped by client.call: say why. A clock off by more than
  // 5 minutes (key_proof_skew) and an allow-list 403 keep the token and only show the message.
  // Either way the token (and with it the contact cache, client.clearToken) is gone: stop the live stream, drop the names.
  function fail(e) {
    if (e && e.kind === "auth") { signedOut(); C.forget().then(function () { show("signin"); say("Your session ended. Sign in again."); $("signin").focus(); }); return; }
    if (e && e.kind === "rebind") { signedOut(); show("signin"); say(e.message); $("signin").focus(); return; }
    say(e && e.message ? e.message : "Something went wrong.");
  }
  function web(path) { (window.browser || window.chrome).tabs.create({ url: cfg.server + path }); window.close(); }
  function when(ms) { return new Date(ms).toLocaleString([], { dateStyle: "short", timeStyle: "short" }); }

  // The extension version, from the manifest the build stamped (Chrome: version_name keeps an rc suffix).
  (function () { try { var m = (window.browser || window.chrome).runtime.getManifest(); $("ext-version").textContent = "v" + (m.version_name || m.version); } catch (e) { /* no runtime in tests */ } })();

  async function ready() {
    cfg = await C.load();
    if (!C.signedIn(cfg)) { show("signin"); return false; }
    if (!(await C.hasAccess(cfg.server))) { show("signin"); say("Access to the server was removed. Sign in again."); return false; }
    return true;
  }

  // Send from one compose box (the Send tab or the thread reply) with its pictures: every picture not yet staged is uploaded
  // (POST /api/v1/attachments, one at a time), then POST /api/v1/messages carries their ids. Nothing is sent while a picture is
  // still being shrunk or the total is over the phone's carrier limit.
  async function doSend(pics, to, box, opts, after) {
    if (!(await ready())) { return; }
    var n = pics.chips.length, block = P.sendBlock(pics.chips, box.value, pics.limit(), pics.device());
    if (block) { say(block); return; }
    pics.setBusy(true);
    try {
      if (n) { say("Sending " + n + (n === 1 ? " picture" : " pictures") + "\u2026", true); }
      var ids = await pics.upload(), body = P.sendBody(to, box.value, ids, opts);
      var r = await C.send(body.to, body.text, body);
      say(n ? "Picture message queued for sending." : "Queued for sending.", true);
      box.value = ""; pics.clear();
      after && after(r);
    } catch (e) {
      if (e && e.code === "unknown_attachment") { pics.forgetIds(); }   // expired on the server: the next Send uploads again
      var t = n && e && (e.kind === "api" || e.status === 413) ? P.errorText(e.status === 429 ? "rate_limited" : e.code, e.detail) : null;
      if (t) { say(t); } else { fail(e); }
    } finally { pics.setBusy(false); }
  }

  // ---- Contact names (spec 8.3): from the encrypted cache at once, revalidated (If-None-Match) when older than 10 minutes, on
  // Refresh contacts and on a live contacts event. Any failure (offline, no read scope) just leaves numbers or the cached names.
  var namesLoaded = null;
  function applyNames(entry) { book = entry ? entry.contacts : []; nameOf = N.index(book); redrawNames(); }
  CC.onChange(applyNames);   // a refresh changed the cache, or it was wiped
  function loadNames() {
    if (!C.signedIn(cfg)) { return Promise.resolve(); }
    if (!namesLoaded) {
      namesLoaded = CC.read(cfg).then(function (entry) {
        applyNames(entry);
        if (CC.isStale(entry, Date.now())) { refreshNames(); }   // not awaited: the cached names are shown meanwhile
      });
    }
    return namesLoaded;
  }
  function refreshNames() {
    if (!C.signedIn(cfg)) { return Promise.resolve({ state: "discarded", entry: null }); }
    return CC.refresh(cfg, C.contactsPage).then(function (r) {
      if (r.state === "error" && r.error && (r.error.kind === "auth" || r.error.kind === "rebind")) { fail(r.error); }
      return r;
    });
  }
  // Names changed under an open view: relabel the list rows, the thread title and the open suggestions in place.
  function redrawNames() {
    convRows.forEach(drawConvName);
    if (current && !$("view-thread").hidden) { var l = N.label(nameOf(current), current); $("thread-title").textContent = clean(l.title); $("thread-number").textContent = clean(l.subtitle); }
    if (document.activeElement === $("to") && $("to").value.trim()) { sugg = S.suggest(book, $("to").value, 6); active = -1; drawSuggest(); }
  }
  function signedOut() { cfg.token = ""; stopLive(); namesLoaded = null; applyNames(null); }

  // Live (spec 8.2/8.3): while the popup is open, GET /api/v1/events; contacts.synced / contacts.changed refresh at once,
  // contacts.changed {reason: forgotten} wipes the cache first. A reconnect may have missed events: refresh then too.
  // 401/403 (an older server or a token without the stream) = no live updates; the 10-minute rule and the button still work.
  function onLive(ev) {
    var d = null;
    try { d = JSON.parse(ev.data); } catch (e) { /* no data */ }
    if (ev.event === "contacts.changed" && d && d.reason === "forgotten") { CC.wipe().then(refreshNames); return; }
    if (ev.event === "contacts.synced" || ev.event === "contacts.changed" || ev.event === "resync") { refreshNames(); }
  }
  function startLive() {
    if (live || !L || !C.signedIn(cfg)) { return; }
    live = L.start({ open: C.openEvents, onEvent: onLive, onConnect: function (n) { if (n > 1) { refreshNames(); } },
      onUnavailable: function () { $("refresh-contacts").dataset.live = "off"; } });
  }
  function stopLive() { if (live) { live.stop(); live = null; } }
  window.addEventListener("pagehide", stopLive);
  window.addEventListener("unload", stopLive);
  // Signed out or in again from another page (options, sign-in tab): this popup's names and stream belong to the old token.
  (window.browser || window.chrome).storage.onChanged.addListener(function (ch, area) {
    if (area === "local" && ch.token && ch.token.newValue !== cfg.token) { signedOut(); }
  });

  async function loadList() {
    show("list");
    if (!(await ready())) { return; }
    try {
      var got = await Promise.all([C.conversations(), loadNames()]), d = got[0], ul = $("convs");
      ul.textContent = ""; convRows = [];
      d.conversations.forEach(function (c) {
        var li = document.createElement("li"), b = document.createElement("button"), a = document.createElement("span"), t = document.createElement("small"),
            row = { address: c.address, a: a, num: document.createElement("small") };
        drawConvName(row); convRows.push(row);
        t.textContent = when(c.last_ts_ms) + " (" + c.count + ")";
        b.append(a, t); b.onclick = function () { openThread(c.address); };
        li.append(b); ul.append(li);
      });
      if (!d.conversations.length) { say("No conversations yet.", true); }
    } catch (e) { fail(e); }
  }

  function drawConvName(row) {
    var l = N.label(nameOf(row.address), row.address);
    row.a.textContent = clean(l.title); row.num.textContent = clean(l.subtitle);
    if (l.subtitle) { row.a.append(row.num); }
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
    if (address !== current) { replyPics.clear(); $("reply").value = ""; }   // pictures never follow the user to another thread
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
  $("open-opts").onclick = function () { (window.browser || window.chrome).runtime.openOptionsPage(); window.close(); };
  $("open-web").onclick = async function () { if (await ready()) { web("/"); } };
  $("open-thread").onclick = function () { if (!current) { return; } web("/conversation/" + encodeURIComponent(current)); };
  $("back").onclick = loadList;
  // Refresh contacts: a conditional re-read of the server's copy (it does not ring the phone).
  $("refresh-contacts").onclick = async function () {
    if (!(await ready())) { return; }
    CC.pressRefresh($("refresh-contacts"), refreshNames, function (t, ok) { if (C.signedIn(cfg)) { say(t, ok); } });
  };
  var sendNow = guarded($("send"), function () {
    return doSend(sendPics, $("to").value.trim(), $("text"), S.sendOptions({ deviceId: $("dev").value, sim: $("sim").value }));
  });

  // ---- Pictures (roadmap E1): Attach, Paste picture from clipboard, paste (Ctrl+V) and drop onto the compose area; each picture
  // is shrunk in the popup (pictures.js, the web app's sizing) to what the chosen phone's carrier limit leaves, shown as a
  // thumbnail with a remove button, and uploaded only when Send is pressed (a removed picture never reaches the server).
  var adapter = P.canvasAdapter(document, window);
  // The phone a send goes to: the Advanced choice on the Send tab, else the account's default (null until GET /devices answered).
  function phoneFor(advanced) {
    var id = (advanced && $("dev").value) || S.deviceChoices(devices).defaultId;
    return devices.filter(function (d) { return d.id === id; })[0] || null;
  }
  function asFile(blob, name, type) {
    try { return new window.File([blob], name, { type: type }); } catch (e) { try { blob.name = name; } catch (x) { /* read-only */ } return blob; }
  }
  // ids: {zone, attach, paste, file, list, summary, text}; advanced: the Send tab (device/SIM choice) or the reply box (default phone).
  function composer(ids, advanced) {
    var me = { chips: [] }, seq = 0, queue = Promise.resolve(), busy = false;
    me.device = function () { return phoneFor(advanced); };
    me.limit = function () { return P.limitFor(me.device(), advanced ? $("sim").value : ""); };
    function text() { return $(ids.text).value; }
    me.draw = function () {
      var ul = $(ids.list), lim = me.limit(), sm;
      ul.textContent = "";
      me.chips.forEach(function (c) {
        var li = document.createElement("li"), rm = document.createElement("button");
        li.className = "pic " + c.state;
        if (c.preview) { var img = document.createElement("img"); img.src = c.preview; img.alt = clean(c.name); li.append(img); }
        else { var w = document.createElement("span"); w.textContent = c.state === "fitting" ? "…" : "▣"; w.setAttribute("title", clean(c.name)); li.append(w); }
        if (c.state === "fitting") { li.setAttribute("aria-busy", "true"); }
        rm.type = "button"; rm.className = "pic-rm"; rm.textContent = "×"; rm.disabled = busy;
        rm.setAttribute("aria-label", "Remove picture"); rm.setAttribute("title", "Remove picture");
        rm.onclick = function () { me.remove(c.key, true); };
        li.append(rm); ul.append(li);
      });
      ul.hidden = !me.chips.length;
      sm = P.summary(me.chips, text(), lim);
      $(ids.summary).textContent = sm.text; $(ids.summary).className = "pic-sum" + (sm.over ? " over" : "");
    };
    function fitOne(c, f) {
      if (me.chips.indexOf(c) < 0) { return Promise.resolve(); }
      var bmp = null;
      return P.fit(f, P.budget(me.limit().bytes, me.chips, text(), "", c.key), adapter).then(function (r) {
        bmp = r.bitmap || null;
        if (me.chips.indexOf(c) < 0) { return null; }
        Object.assign(c, { blob: r.blob, type: r.type, name: r.name, size: r.size, state: "ready", preview: bmp ? adapter.preview(bmp) : null });
        if (bmp) { return null; }
        return adapter.decode(r.blob).then(function (b) { c.preview = adapter.preview(b); adapter.release(b); }, function () { /* a GIF without a preview */ });
      }, function (e) {
        me.remove(c.key, false);
        say(P.errorText(e && e.code, e && e.detail) || "This picture could not be added.");
      }).then(function () { if (bmp) { adapter.release(bmp); } me.draw(); });
    }
    // Adds picture files in the order given; each is fitted to what the earlier ones left. Resolves when all are fitted.
    me.add = function (files) {
      var r = P.checkAdd(me.chips.length, files);
      if (r.refused.length) { say(P.errorText(r.refused[0].code)); }
      r.accepted.forEach(function (f) {
        var c = { key: "p" + (++seq), name: String(f.name || "picture"), type: P.normType(f.type, f.name), origSize: f.size || 0, size: 0,
                  state: "fitting", preview: null, blob: null, id: null };
        me.chips.push(c);
        queue = queue.then(function () { return fitOne(c, f); });
      });
      me.draw();
      return queue;
    };
    me.remove = function (key, focusNext) {
      var i = me.chips.map(function (c) { return c.key; }).indexOf(key);
      if (i < 0) { return; }
      me.chips.splice(i, 1); me.draw();
      if (focusNext) {
        var rest = $(ids.list).children, next = rest[Math.min(i, rest.length - 1)];
        (next && next.children[next.children.length - 1] || $(ids.attach)).focus();
      }
    };
    me.clear = function () { me.chips = []; me.draw(); };
    me.forgetIds = function () { me.chips.forEach(function (c) { c.id = null; }); };
    me.setBusy = function (on) {
      busy = !!on; $(ids.attach).disabled = busy; $(ids.paste).disabled = busy;
      if (busy) { $(ids.list).setAttribute("aria-busy", "true"); } else { $(ids.list).removeAttribute("aria-busy"); }
      me.draw();
    };
    // The staged ids in order; pictures already staged by an earlier, failed Send are not uploaded twice.
    me.upload = async function () {
      for (var i = 0; i < me.chips.length; i++) {
        var c = me.chips[i];
        if (!c.id) { c.id = (await C.uploadPicture(c.blob, c.type, c.name)).id; }
      }
      return me.chips.map(function (c) { return c.id; });
    };
    // "Paste picture from clipboard": navigator.clipboard.read() on this click (Chrome may ask for permission; a refusal or a
    // browser without read() says to use Ctrl+V, which the paste event below handles everywhere).
    me.pasteFromClipboard = async function () {
      var cb = window.navigator && window.navigator.clipboard, items, files = [];
      if (!cb || typeof cb.read !== "function") { say(P.clipboardError({ name: "unsupported" })); return; }
      try { items = await cb.read(); } catch (e) { say(P.clipboardError(e)); return; }
      try {
        for (var i = 0; i < (items || []).length; i++) {
          var t = P.clipboardType(items[i].types);
          if (t) { files.push(asFile(await items[i].getType(t), P.pastedName(t, files.length + 1), t)); }
        }
      } catch (e) { say(P.clipboardError(e)); return; }
      if (!files.length) { say(P.NO_PICTURE); return; }
      await me.add(files);
    };
    $(ids.attach).onclick = function () { $(ids.file).click(); };
    $(ids.file).addEventListener("change", function () { var f = Array.prototype.slice.call($(ids.file).files || []); $(ids.file).value = ""; me.add(f); });
    $(ids.paste).onclick = function () { return me.pasteFromClipboard(); };
    $(ids.text).addEventListener("input", function () { if (me.chips.length) { me.draw(); } });
    var zone = $(ids.zone);
    zone.addEventListener("dragover", function (e) {
      if (busy || !P.hasFiles(e.dataTransfer)) { return; }
      e.preventDefault(); e.dataTransfer.dropEffect = "copy"; zone.classList.add("dropping");
    });
    zone.addEventListener("dragleave", function (e) { if (!e.relatedTarget || !zone.contains || !zone.contains(e.relatedTarget)) { zone.classList.remove("dropping"); } });
    zone.addEventListener("drop", function (e) {
      zone.classList.remove("dropping");
      var f = P.filesOf(e.dataTransfer);
      if (!f.length) { return; }                 // dropped text keeps the browser's own behaviour
      e.preventDefault();
      if (!busy) { me.add(f); }
    });
    return me;
  }
  var sendPics = composer({ zone: "view-send", attach: "attach", paste: "paste-pic", file: "pic-file", list: "pics", summary: "pics-summary", text: "text" }, true);
  var replyPics = composer({ zone: "view-thread", attach: "reply-attach", paste: "reply-paste", file: "reply-file", list: "reply-pics", summary: "reply-summary", text: "reply" }, false);
  // Ctrl+V of a picture anywhere in the popup goes to the visible compose box; a text paste is left alone.
  document.addEventListener("paste", function (e) {
    var pics = !$("view-send").hidden ? sendPics : !$("view-thread").hidden ? replyPics : null, f = P.filesOf(e.clipboardData);
    if (!pics || !f.length) { return; }
    e.preventDefault(); pics.add(f);
  });
  // A file dropped outside the compose area must not navigate the popup to it.
  window.addEventListener("dragover", function (e) { if (P.hasFiles(e.dataTransfer)) { e.preventDefault(); } });
  window.addEventListener("drop", function (e) { if (P.hasFiles(e.dataTransfer)) { e.preventDefault(); } });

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
      sendPics.draw(); replyPics.draw();
    } catch (e) { /* the advanced choices are optional */ }
  }
  $("dev").onchange = function () { drawSims(); sendPics.draw(); };
  $("sim").onchange = function () { sendPics.draw(); };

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
    return doSend(replyPics, current, $("reply"), {}, function () { setTimeout(function () { openThread(current); }, 800); });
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
    ready().then(function (ok) { if (ok) { loadAdvanced(); loadNames(); startLive(); } });
  });
})();
