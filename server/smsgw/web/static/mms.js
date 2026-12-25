// MMS on the Conversations page (spec §5): attach (button, paste, drop on the thread or on a conversation row), fit in the browser
// (mmsfit.js), upload with progress (POST /api/v1/attachments), chips, the size meter against the phone's carrier limit, send
// through compose.js, and the attachments of received/sent MMS in the thread with the lightbox. Decisions live in attachmodel.js
// and mmsfit.js (node-tested); this file is DOM glue. No innerHTML; remote text goes through textContent (SG.el / SG.clean).
(function () {
  "use strict";
  var SG = window.SG, A = window.SGAttach, F = window.SGFit;
  var $ = function (id) { return document.getElementById(id); };
  // The compose state is ONE draft object (cur); the pages swap it per conversation / contact (swap, below), so staged files, the
  // subject and the text never follow the user to another recipient. Async work (fit, upload) holds the draft it started in (d):
  // it keeps going, and updates that draft, after the user has moved on.
  function blank() { return { chips: [], files: {}, xhrs: {}, subjectOpen: false, subject: "", text: "", to: "", sent: false }; }
  var cur = blank(), ctx = null, dragDepth = 0;
  var adapter = F.canvasAdapter(document, window);

  function current() { return window.SGCompose && window.SGCompose.current ? window.SGCompose.current() : { device: null, sim: "" }; }
  function limit() { var c = current(); return A.limitFor(c.device, c.sim); }
  function text(d) { if (d && d !== cur) { return d.text; } var t = $("text"); return t ? t.value : ""; }
  function subject(d) { if (d && d !== cur) { return d.subjectOpen ? d.subject : ""; } return cur.subjectOpen ? $("mms-subject").value : ""; }

  // ---- drawing the compose state ----
  function ring(chip) {
    var NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), bg = document.createElementNS(NS, "circle"), fg = document.createElementNS(NS, "circle");
    svg.setAttribute("class", "chip-ring"); svg.setAttribute("viewBox", "0 0 36 36"); svg.setAttribute("aria-hidden", "true");
    [bg, fg].forEach(function (c, i) { c.setAttribute("cx", "18"); c.setAttribute("cy", "18"); c.setAttribute("r", "15"); c.setAttribute("class", i ? "ring-fg" : "ring-bg"); svg.appendChild(c); });
    var len = 2 * Math.PI * 15;
    fg.setAttribute("stroke-dasharray", String(len));
    fg.setAttribute("stroke-dashoffset", String(len * (1 - (chip.progress || 0))));
    return svg;
  }

  function chipNode(c) {
    var lim = limit(), status, li;
    if (c.state === "fitting") { status = "Preparing…"; }
    else if (c.state === "uploading") { status = "Uploading " + Math.round((c.progress || 0) * 100) + "%"; }
    else if (c.state === "ready") { status = A.fmt(c.size); }
    else { status = A.errorText(c.error, lim); }
    var thumb = c.preview ? SG.el("img", { class: "chip-thumb", src: c.preview, alt: "" })
                          : SG.el("span", { class: "chip-thumb chip-icon" }, SG.icon(c.kind === "image" || c.kind === "gif" ? "eye" : "file"));
    var info = SG.el("span", { class: "chip-info" }, SG.el("span", { class: "chip-name", text: SG.clean(c.name) }),
      SG.el("span", { class: "chip-status", text: status }));
    li = SG.el("li", { class: "chip " + c.state, "data-key": c.key }, thumb, info);
    if (c.state === "fitting" || c.state === "uploading") {
      var pb = SG.el("span", { class: "chip-progress", role: "progressbar", "aria-label": "Upload of " + SG.clean(c.name), "aria-valuemin": "0",
        "aria-valuemax": "100", "aria-valuenow": String(Math.round((c.progress || 0) * 100)) }, ring(c));
      li.appendChild(pb);
    }
    if (c.state === "error") {
      li.appendChild(SG.el("span", { class: "chip-err-icon" }, SG.icon("warning")));
      if (A.retryable(c.error)) {
        li.appendChild(SG.iconButton({ icon: "refresh", label: "Retry " + SG.clean(c.name), kind: "subtle", cls: "chip-retry",
          onclick: function () { retry(c.key); } }));
      }
    }
    li.appendChild(SG.iconButton({ icon: "x", label: "Remove " + SG.clean(c.name), kind: "subtle", cls: "chip-remove",
      onclick: function () { remove(c.key, true); } }));
    return li;
  }

  function render() {
    var box = $("mms-box"), list = $("mms-chips"), btn = $("send-btn");
    if (!box) { return; }
    var focusKey = document.activeElement && document.activeElement.closest && document.activeElement.closest(".chip");
    var focusCls = focusKey && document.activeElement.classList.contains("chip-retry") ? "chip-retry" : "chip-remove";
    focusKey = focusKey ? focusKey.getAttribute("data-key") : null;
    SG.clear(list);
    cur.chips.forEach(function (c) { list.appendChild(chipNode(c)); });
    box.hidden = cur.chips.length === 0;
    $("mms-subject-btn").hidden = cur.chips.length === 0;
    $("mms-subject-row").hidden = !(cur.subjectOpen && cur.chips.length);
    var lim = limit(), m = A.meter(cur.chips, text(), subject(), lim), st = A.sendState(cur.chips, text(), subject(), lim, current().device);
    $("mms-meter-text").textContent = m.text;
    $("mms-over").textContent = m.overText;
    $("mms-over").hidden = !m.over;
    $("mms-meter").classList.toggle("over", !!m.over);
    $("mms-beta").hidden = !(cur.chips.length && A.BETA && A.canMms(current().device));
    $("mms-reason").textContent = cur.chips.length && !st.ok ? st.reason : "";
    $("mms-reason").hidden = !(cur.chips.length && !st.ok);
    if (btn) { SG.setIcon(btn, "send", A.sendLabel(cur.chips)); }
    var ta = $("text");
    if (ta) { if (cur.chips.length) { ta.removeAttribute("required"); } else { ta.setAttribute("required", ""); } }
    if (focusKey) {
      var again = list.querySelector('li[data-key="' + focusKey + '"] .' + focusCls) || list.querySelector('li[data-key="' + focusKey + '"] .chip-remove');
      if (again) { again.focus(); }
    }
  }

  function say(msg) { var r = $("mms-live"); if (r) { r.textContent = msg; } }
  function dispatch(a, d) { d = d || cur; d.chips = A.reduce(d.chips, a); if (d === cur) { render(); } }

  // ---- fitting + upload ----
  var csrfTok = null;      // one token for all uploads and thumbnails of the page; dropped when the server refuses it
  function csrf() {
    if (csrfTok) { return Promise.resolve(csrfTok); }
    return SG.api("GET", "/api/v1/auth/csrf").then(function (r) { csrfTok = r.ok && r.data ? r.data.csrf_token : null; return csrfTok; });
  }
  function upload(d, blob, type, name, thumbOf, onProgress, retried) {
    return csrf().then(function (tok) {
      return new Promise(function (resolve) {
        var x = new XMLHttpRequest(), dr = d;
        x.open("POST", "/api/v1/attachments" + (thumbOf ? "?thumb_of=" + encodeURIComponent(thumbOf) : ""));
        x.setRequestHeader("Content-Type", type);
        if (tok) { x.setRequestHeader("X-CSRF-Token", tok); }
        if (name) { x.setRequestHeader("X-Filename", encodeURIComponent(name)); }
        if (onProgress && x.upload) { x.upload.onprogress = function (e) { if (e.lengthComputable) { onProgress(e.loaded / e.total); } }; }
        x.onload = function () {
          var d = null;
          try { d = JSON.parse(x.responseText); } catch (e) { d = null; }
          if (x.status === 401) { window.location.href = "/login"; }        // the session ended: sign in again (like api.js)
          if (x.status === 403 && !retried && d && /CSRF/i.test(d.error || "")) {   // stale token: fetch a fresh one, retry once
            csrfTok = null;
            resolve(upload(dr, blob, type, name, thumbOf, onProgress, true));
            return;
          }
          resolve({ status: x.status, ok: x.status >= 200 && x.status < 300, data: d, xhr: x });
        };
        x.onerror = function () { resolve({ status: 0, ok: false, data: null }); };
        x.onabort = function () { resolve({ status: -1, ok: false, data: null }); };
        if (onProgress) { d.xhrs[onProgress.key] = x; }
        x.send(blob);
      });
    });
  }

  function process(key, d) {
    d = d || cur;
    var c = A.find(d.chips, key), file = d.files[key];
    if (!c || !file) { return; }
    var budget = A.budget(limit().bytes, d.chips, text(d), subject(d), key), bmp = null;
    F.fit(file, budget, adapter).then(function (r) {
      bmp = r.bitmap || null;
      var preview = bmp ? adapter.preview(bmp) : null;
      if (!A.find(d.chips, key)) { return null; }
      dispatch({ type: "fitted", key: key, size: r.size, mime: r.type, name: r.name, preview: preview }, d);
      var prog = function (v) { dispatch({ type: "progress", key: key, value: v }, d); };
      prog.key = key;
      return upload(d, r.blob, r.type, r.name, null, prog).then(function (res) {
        delete d.xhrs[key];
        if (!A.find(d.chips, key)) {                           // removed while uploading: drop the staged copy too
          if (res.ok && res.data) { SG.api("DELETE", "/api/v1/attachments/" + encodeURIComponent(res.data.id)); }
          return null;
        }
        if (!res.ok) {
          var code = res.status === 0 ? "network" : res.status === 429 ? "rate_limited" : (res.data && res.data.error) || ("http_" + res.status);
          dispatch({ type: "failed", key: key, code: code, detail: res.data && res.data.detail }, d);
          if (d === cur) { say(SG.clean(c.name) + ": " + A.errorText({ code: code }, limit())); }
          return null;
        }
        dispatch({ type: "uploaded", key: key, id: res.data.id }, d);
        if (d === cur) { say(A.announcement(d.chips, text(), subject(), limit())); }
        if (!bmp) { return null; }
        return F.thumbnail(bmp, adapter).then(function (tb) {         // best effort: the bubble falls back to the full image
          if (!tb) { return null; }
          return upload(d, tb, "image/jpeg", null, res.data.id).then(function (t) { if (t.ok) { dispatch({ type: "thumb", key: key, id: t.data.id }, d); } });
        });
      });
    }, function (err) {
      dispatch({ type: "failed", key: key, code: (err && err.code) || "decode", detail: err && err.detail }, d);
      if (d === cur) { say(SG.clean(c.name) + ": " + A.errorText({ code: err && err.code, detail: err && err.detail }, limit())); }
    }).then(function () { if (bmp) { adapter.release(bmp); } }, function () { if (bmp) { adapter.release(bmp); } });
  }

  function addFiles(list) {
    var d = cur;
    var arr = Array.prototype.slice.call(list || []).filter(function (f) { return f && typeof f.size === "number"; });
    if (!arr.length) { return; }
    arr.forEach(function (f) {
      var c = A.newChip(f);
      d.files[c.key] = f;
      dispatch({ type: "add", chip: c }, d);
    });
    say(A.announcement(d.chips, text(), subject(), limit()));
    // one at a time, in the order given: each file is fitted to what the earlier ones left
    var keys = d.chips.filter(function (c) { return c.state === "fitting"; }).map(function (c) { return c.key; });
    keys.reduce(function (p, k) { return p.then(function () { return new Promise(function (r) { process(k, d); waitSettled(k, r, d); }); }); }, Promise.resolve());
  }
  function waitSettled(key, done, d) {
    var t = setInterval(function () { var c = A.find(d.chips, key); if (!c || c.state !== "fitting") { clearInterval(t); done(); } }, 50);
  }

  function remove(key, focusNext, d, quiet) {
    d = d || cur;
    var c = A.find(d.chips, key), idx = d.chips.indexOf(c);
    if (!c) { return; }
    if (d.xhrs[key]) { try { d.xhrs[key].abort(); } catch (e) { /* already done */ } delete d.xhrs[key]; }
    if (c.id && !quiet) { SG.api("DELETE", "/api/v1/attachments/" + encodeURIComponent(c.id)); }       // 409 once sent: nothing to do
    delete d.files[key];
    dispatch({ type: "remove", key: key }, d);
    if (d !== cur) { return; }
    say(SG.clean(c.name) + " removed. " + A.announcement(d.chips, text(), subject(), limit()));
    if (focusNext) {
      var rest = $("mms-chips").querySelectorAll(".chip-remove");
      var to = rest[Math.min(idx, rest.length - 1)] || $("mms-attach");
      to.focus();
    }
  }
  function retry(key) { dispatch({ type: "retry", key: key }); process(key); }

  function clearAll() {
    cur.chips = []; cur.files = {}; cur.subjectOpen = false;
    if ($("mms-subject")) { $("mms-subject").value = ""; }
    $("mms-subject-btn").setAttribute("aria-expanded", "false");
    render();
  }

  // ---- drafts: the compose state of one conversation / contact (draftmodel.js keeps them by key) ----
  function isEmpty(d) { return !d || (!d.chips.length && !(d.text || "").trim() && !(d.subjectOpen && (d.subject || "").trim())); }
  function paintSubject() {
    var sb = $("mms-subject-btn");
    if ($("mms-subject")) { $("mms-subject").value = cur.subjectOpen ? cur.subject : ""; }
    if (sb) { sb.setAttribute("aria-expanded", cur.subjectOpen ? "true" : "false"); SG.setIcon(sb, "edit", cur.subjectOpen ? "Remove subject" : "Add subject"); }
  }
  // Parks the draft on screen (text and subject read from the page) and shows `next` (or an empty one) in its place. Uploads still
  // running in the parked draft carry on and finish into it. `to` is the number the shown composer sends to.
  function swap(next, to, label) {
    var out = cur;
    out.text = text(); out.subject = out.subjectOpen && $("mms-subject") ? $("mms-subject").value : out.subject;
    cur = next || blank();
    cur.to = to || ""; cur.label = label || "";
    var t = $("text"); if (t) { t.value = cur.text || ""; }
    paintSubject();
    render();
    return out;
  }
  // Releases what a draft staged on the server (explicit discard, or the contact it belonged to is gone).
  function dispose(d) {
    if (!d) { return; }
    if (d === cur) { discard(); var t = $("text"); if (t) { t.value = ""; } return; }
    d.chips.slice().forEach(function (c) { remove(c.key, false, d); });
    d.text = ""; d.subject = ""; d.subjectOpen = false;
  }
  var sending = null;
  // A send failed with unknown_attachment: find out which staged files the server no longer has and drop only those chips.
  function pruneExpired(d) {
    var ready = d.chips.filter(function (c) { return c.state === "ready" && c.id; });
    Promise.all(ready.map(function (c) {
      return fetch("/api/v1/attachments/" + encodeURIComponent(c.id), { method: "GET", headers: { Range: "bytes=0-0" }, credentials: "same-origin" })
        .then(function (r) { return r.status === 404 ? c : null; }, function () { return null; });
    })).then(function (gone) {
      var lost = gone.filter(Boolean);
      lost.forEach(function (c) { remove(c.key, false, d, true); });
      if (lost.length) {
        var msg = lost.map(function (c) { return SG.clean(c.name); }).join(", ") + (lost.length === 1 ? " expired" : " expired") + " and was removed from the message. Attach it again.";
        SG.flash("Not sent: " + msg); say(msg);
      }
    });
  }

  // ---- compose.js hooks ----
  function composeOptions(opts) {
    opts.extra = function (to) {
      sending = null;
      if (!window.SGDraft.sameTarget(cur.to, to)) {         // the composer must still be the one the user sees (final review H1/H2)
        SG.flash("Not sent: this message was prepared for another recipient. Reopen the conversation and try again."); return false;
      }
      if (!cur.chips.length) { sending = cur; return null; }
      var st = A.sendState(cur.chips, text(), subject(), limit(), current().device);
      if (!st.ok) { SG.flash("Not sent: " + st.reason); say(st.reason); return false; }
      var o = { attachments: A.readyIds(cur.chips) };
      if (subject().trim()) { o.subject = subject().trim(); }
      sending = cur;
      return o;
    };
    opts.errorText = function (code, detail) {
      if (code === "unknown_attachment" && sending) { pruneExpired(sending); }
      return cur.chips.length || (sending && sending.chips.length) ? A.sendErrorText(code, detail) : null;
    };
    var prevSent = opts.onSent;          // the page's own hook (Contacts popover) runs after the chips are cleared
    opts.onSent = function (jobs) {
      var d = sending; sending = null;
      if (d && d !== cur) { d.sent = true; d.chips = []; d.files = {}; d.text = ""; d.subject = ""; }    // sent from a draft the user has left
      else if (cur.chips.length) { clearAll(); say("MMS queued for sending."); }
      if (prevSent) { prevSent(jobs, d); }
    };
    var prev = opts.onDevices;
    opts.onDevices = function (d) { render(); if (prev) { prev(d); } };
    return opts;
  }

  // ---- received / sent attachments in a bubble ----
  function decorate(m, who) {
    if (m.kind !== "mms") { return null; }
    var head = null, atts = null, lines = [];
    if (m.subject) { lines.push(SG.el("strong", { class: "mms-subj", text: SG.clean(m.subject) })); }
    var g = A.groupLine(m, ctx && ctx.lookup);
    if (g) { lines.push(SG.el("span", { class: "mms-group muted" }, SG.icon("users"), " ", SG.el("span", { text: SG.clean(g) }))); }
    if (lines.length) { head = SG.el.apply(null, ["div", { class: "mms-head" }].concat(lines)); }
    if ((m.attachments || []).length) {
      atts = SG.el("div", { class: "mms-atts" });
      m.attachments.forEach(function (a) { atts.appendChild(attNode(a, who)); });
    }
    return { head: head, attachments: atts };
  }

  function attNode(a, who) {
    var d = A.display(a, who);
    if (d.kind === "pending") { return SG.el("div", { class: "att att-pending", role: "status" }, SG.icon("spinner"), " ", SG.el("span", { text: d.label })); }
    if (d.kind === "missing") { return SG.el("div", { class: "att att-missing" }, SG.icon("ban"), " ", SG.el("span", { text: d.label })); }
    if (d.kind === "image") {
      var img = SG.el("img", { src: d.thumb, alt: SG.clean(d.alt), loading: "lazy", decoding: "async" });
      return SG.el("a", { class: "att att-image", href: d.src, "data-att": a.id, "aria-label": "Open " + SG.clean(d.alt),
        onclick: function (ev) { if (ev.button === 0 && !ev.ctrlKey && !ev.metaKey && !ev.shiftKey) { ev.preventDefault(); openLightbox(a.id, ev.currentTarget); } } }, img);
    }
    if (d.kind === "video") { return SG.el("video", { class: "att att-video", src: d.src, controls: true, preload: "none", "aria-label": SG.clean(d.label) }); }
    if (d.kind === "audio") { return SG.el("audio", { class: "att att-audio", src: d.src, controls: true, preload: "none", "aria-label": SG.clean(d.label) }); }
    var icon = d.kind === "card" ? "users" : "file";
    return SG.el("a", { class: "att att-file", href: d.src, download: "", "aria-label": "Download " + SG.clean(d.label) + ", " + d.size },
      SG.icon(icon), SG.el("span", { class: "att-name", text: SG.clean(d.label) }), SG.el("span", { class: "att-size muted", text: d.size }));
  }

  function openLightbox(id, opener) {
    var list = A.gallery(ctx ? ctx.entries() : []);
    var i = list.map(function (x) { return x.id; }).indexOf(id);
    if (i >= 0 && window.SGLightbox) { window.SGLightbox.open(list, i, opener); }
  }

  // ---- drop targets ----
  function hasFiles(ev) { return A.dragKind(ev.dataTransfer) === "files"; }
  function dtFiles(dt) {      // dt.files, else the file items (some browsers only expose a dragged page image there)
    var out = Array.prototype.slice.call(dt.files || []);
    if (!out.length && dt.items) {
      Array.prototype.forEach.call(dt.items, function (it) { var f = it && it.kind === "file" && it.getAsFile ? it.getAsFile() : null; if (f) { out.push(f); } });
    }
    return out;
  }
  function describe(dt) {
    var d = { types: dt.types, items: dt.items, files: (dt.files || []).length, html: "", uri: "" };
    try { d.html = dt.getData("text/html"); d.uri = dt.getData("text/uri-list"); } catch (e) { /* only readable on drop */ }
    return d;
  }
  function overlayText() {
    var c = current(), n = ctx ? ctx.number() : "", sim = c.device ? A.limitFor(c.device, c.sim).simLabel : "";
    return "Drop to attach — sending to " + (n || "this conversation") + (c.device ? " from " + sim : "");
  }
  var shown = false;
  function showOverlay(on) {
    var o = $("drop-overlay");
    if (!o || shown === !!on) { return; }
    shown = !!on;
    if (on) { $("drop-overlay-text").textContent = SG.clean(overlayText()); }
    o.hidden = !on;
    var w = $("text-wrap");      // the message box itself: dashed outline + "Drop to attach", raised above the card overlay
    if (w) { w.classList.toggle("dropping", !!on); }
    var h = $("text-drop"); if (h) { h.hidden = !on; }
    say(on ? "Drop to attach" : "");
  }

  function mount(c) {
    ctx = c;
    ctx.lookup = c.lookup || null;
    // c.pane: the element (or id) that is the drop target; the Conversations page uses its thread pane, Messages its send card,
    // Contacts the composer popover. c.list (conversation rows) is optional.
    var pane = c.pane ? (typeof c.pane === "string" ? $(c.pane) : c.pane) : $("conv-pane"), input = $("mms-file");
    $("mms-attach").addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () { addFiles(input.files); input.value = ""; });
    $("mms-subject-btn").addEventListener("click", function () {
      cur.subjectOpen = !cur.subjectOpen;
      this.setAttribute("aria-expanded", cur.subjectOpen ? "true" : "false");
      SG.setIcon(this, "edit", cur.subjectOpen ? "Remove subject" : "Add subject");
      render();
      if (cur.subjectOpen) { $("mms-subject").focus(); } else { $("mms-subject").value = ""; }
    });
    ["input", "change"].forEach(function (t) { $("mms-subject").addEventListener(t, render); });
    $("text").addEventListener("input", function () { if (cur.chips.length) { render(); } });
    ["device", "sim"].forEach(function (id) { var e = $(id); if (e) { e.addEventListener("change", render); } });
    // paste an image into the message box
    $("text").addEventListener("paste", function (ev) {
      var items = ev.clipboardData && ev.clipboardData.files;
      if (items && items.length) { ev.preventDefault(); addFiles(items); }
    });
    // the pane (Conversations: the thread; Messages: the send card; Contacts: the composer) is one big drop target while dragging
    // files, whatever child is under the pointer (message box, chips, buttons, subject). A counter keeps child enter/leave from flickering.
    function reset() { dragDepth = 0; showOverlay(false); }
    pane.addEventListener("dragenter", function (ev) {
      if (!hasFiles(ev)) { return; }
      ev.preventDefault(); dragDepth++;
      if (ctx.number()) { showOverlay(true); }
    });
    pane.addEventListener("dragover", function (ev) {
      if (!hasFiles(ev)) { return; }
      ev.preventDefault(); ev.dataTransfer.dropEffect = "copy";
    });
    pane.addEventListener("dragleave", function (ev) {
      if (!hasFiles(ev)) { return; }
      dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) { showOverlay(false); }
    });
    pane.addEventListener("drop", function (ev) {
      reset();
      var kind = A.dropKind(describe(ev.dataTransfer));
      if (kind === "files") {
        ev.preventDefault();                      // never inserted into the message box, never navigates
        if (!ctx.number()) { return; }
        addFiles(dtFiles(ev.dataTransfer));
        var t = $("text"); if (t) { t.focus(); }
      } else if (kind === "webimage") {
        ev.preventDefault();                      // an image dragged from another page that gave no file: no URL in the message
        SG.flash(A.DROP_HINT); say(A.DROP_HINT);
      }
    });
    ["dragend", "drop"].forEach(function (t) { document.addEventListener(t, reset); });
    document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && dragDepth) { reset(); } });
    document.addEventListener("dragleave", function (ev) {      // the drag left the window
      var x = ev.clientX, y = ev.clientY;      // Chromium reports (0, 0) when the drag leaves the window; others report a point outside it
      if (!ev.relatedTarget && ((!x && !y) || x < 0 || y < 0 || x >= window.innerWidth || y >= window.innerHeight)) { reset(); }
    });
    // a conversation row: open that thread with the files attached (sending still needs a click)
    var list = c.list;
    if (list) {
      list.addEventListener("dragover", function (ev) {
        var a = ev.target.closest ? ev.target.closest("a.conv-item") : null;
        if (!a || !hasFiles(ev)) { return; }
        ev.preventDefault(); ev.dataTransfer.dropEffect = "copy";
        Array.prototype.forEach.call(list.querySelectorAll("a.conv-item.drop-target"), function (x) { if (x !== a) { x.classList.remove("drop-target"); } });
        a.classList.add("drop-target");
      });
      list.addEventListener("dragleave", function (ev) {
        var a = ev.target.closest ? ev.target.closest("a.conv-item") : null;
        if (a && !a.contains(ev.relatedTarget)) { a.classList.remove("drop-target"); }
      });
      list.addEventListener("drop", function (ev) {
        var a = ev.target.closest ? ev.target.closest("a.conv-item") : null;
        Array.prototype.forEach.call(list.querySelectorAll("a.conv-item.drop-target"), function (x) { x.classList.remove("drop-target"); });
        if (!a || !hasFiles(ev)) { return; }
        ev.preventDefault();
        var fl = dtFiles(ev.dataTransfer);
        c.open(a.getAttribute("data-number"));
        addFiles(fl);
      });
    }
    // anywhere else a dropped file must not navigate the page away
    window.addEventListener("dragover", function (ev) { if (hasFiles(ev)) { ev.preventDefault(); } });
    window.addEventListener("drop", function (ev) { if (hasFiles(ev)) { ev.preventDefault(); } });
    render();
  }

  // Drops every staged file (and its server copy): the Contacts popover was closed without sending.
  function discard() { cur.chips.slice().forEach(function (c) { remove(c.key, false); }); if (cur.subjectOpen) { clearAll(); } }

  // L3: leaving the page with staged (or uploading) attachments would silently drop them.
  window.addEventListener("beforeunload", function (ev) { if (cur && cur.chips && cur.chips.length) { ev.preventDefault(); ev.returnValue = ""; } });

  window.SGMms = { mount: mount, discard: discard, swap: swap, dispose: dispose, isEmpty: isEmpty, isCurrent: function (d) { return d === cur; }, setTo: function (to) { cur.to = to || ""; }, count: function () { return cur.chips.length; }, composeOptions: composeOptions, decorate: decorate, addFiles: addFiles, refresh: render,
                   setLookup: function (fn) { if (ctx) { ctx.lookup = fn; } } };
})();
