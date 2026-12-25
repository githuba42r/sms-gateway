(function () {
  "use strict";
  // Task 54: the Conversations page. Left: the list (GET /api/v1/conversations, newest first). Right: the selected thread, ONE stream
  // from GET /api/v1/messages (the phone's messages plus the gateway's own sends as outbound bubbles with a status, Task 53), read
  // newest page first (order=desc) and paged backwards with "load earlier". Picking a conversation swaps the thread in place and
  // pushes /conversation/<number>; /conversation/<number> renders this same page with that thread preselected. What is drawn is
  // decided in convmodel.js / threadmodel.js (node-tested); this file is the DOM glue.
  var SG = window.SG, T = window.SGThread, M = window.SGConv, C = window.SGContacts, Menu = window.SGMenu, P = window.SGPop, D = window.SGDrag;
  var $ = function (id) { return document.getElementById(id); };
  var root = $("convs"), listEl = $("conversations"), scrollEl = $("thread-scroll"), threadEl = $("thread");
  var number = "", entries = [], older = null, sig = null, convs = [], lookup = function () { return ""; };
  var gen = 0, loading = null, again = false;       // gen: a thread switch invalidates reads that are still in flight

  function narrow() { return !!(window.matchMedia && window.matchMedia(M.NARROW_QUERY).matches); }

  // ---- list ----
  function convLink(address) {
    var as = listEl.querySelectorAll("a.conv-item");
    for (var i = 0; i < as.length; i++) { if (as[i].getAttribute("data-number") === address) { return as[i]; } }
    return null;
  }
  // Task 61: a redraw wanted while a row is being dragged, a context menu or a delete confirm is open waits until it closes (the row
  // the user is working on must stay in the page, focus must not be lost). The data is already current; flush() draws it.
  var listStale = false, threadStale = false, staleMode, flushTimer = null;
  function held() { return !!dragRow || Menu.isOpen() || !!bulk.address || !!del.id; }
  function flush() {
    window.clearTimeout(flushTimer); flushTimer = null;
    if (held()) { flushTimer = window.setTimeout(flush, 250); return; }
    if (listStale) { listStale = false; renderList(true); }
    if (threadStale) { threadStale = false; render(staleMode); }
  }
  function defer() { if (flushTimer === null) { flushTimer = window.setTimeout(flush, 250); } }
  // The focused control of a container as {id, kind}, to give the same control focus again after a redraw.
  function focusMark(box, rowSel, idAttr) {
    var ae = document.activeElement, row = ae && box.contains(ae) && ae.closest ? ae.closest(rowSel) : null;
    if (!row) { return null; }
    var kind = ae === row ? "" : (ae.className || "").split(" ").filter(function (c) { return /^(conv-item|conv-more|msg-more|msg-del)$/.test(c); })[0] || "";
    return { id: row.getAttribute(idAttr), kind: kind };
  }
  function focusBack(box, rowSel, idAttr, mark) {
    if (!mark) { return; }
    var rows = box.querySelectorAll(rowSel), row = null;
    for (var i = 0; i < rows.length; i++) { if (rows[i].getAttribute(idAttr) === mark.id) { row = rows[i]; } }
    var t = row && (mark.kind ? row.querySelector("." + mark.kind) : row);
    if (t && t.focus) { t.focus({ preventScroll: true }); }
  }
  function renderList(force) {
    if (!force && held()) { listStale = true; defer(); return; }
    listStale = false;
    var mark = focusMark(listEl, "li.conv-row", "data-number");
    var rows = M.convRows(convs, lookup, Date.now());
    SG.clear(listEl);
    $("conv-empty").hidden = rows.length > 0;
    rows.forEach(function (r) {
      var a = SG.el("a", { class: "conv-item" + (r.unread ? " unread" : ""), href: r.path, "data-number": r.address });
      if (r.address === number) { a.setAttribute("aria-current", "true"); }
      a.appendChild(SG.el("span", { class: "conv-line" },
        SG.el("span", { class: "conv-name", text: SG.clean(r.title) }),
        SG.el("span", { class: "conv-time", title: r.when, text: r.time })));
      var tail = SG.el("span", { class: "conv-tail" });
      if (r.unread) {       // Task 56: the count is read out ("3 unread messages"), the badge itself is decoration
        tail.appendChild(SG.el("span", { class: "conv-unread", "aria-hidden": "true", text: r.unreadText }));
        tail.appendChild(SG.el("span", { class: "visually-hidden", text: r.unreadLabel }));
      }
      tail.appendChild(SG.el("span", { class: "conv-count", text: r.countText }));
      a.setAttribute("draggable", "false");          // the row (not its link) is what is dragged: a link would carry its URL (the number)
      a.appendChild(SG.el("span", { class: "conv-line muted" }, SG.el("span", { class: "conv-sub", text: SG.clean(r.subtitle) }), tail));
      var more = SG.iconButton({ icon: "more", label: "Conversation actions for " + SG.clean(r.title), kind: "subtle", cls: "conv-more",
        attrs: { "aria-haspopup": "menu", "aria-expanded": "false" },
        onclick: function (ev) { Menu.openFromButton(ev.currentTarget, convSpec(r.address, more), ev); } });
      var li = SG.el("li", { class: "conv-row", "data-number": r.address }, a, more);
      if (dragOn()) { li.setAttribute("draggable", "true"); }
      listEl.appendChild(li);
    });
    keys.prune(rows.map(function (r) { return r.address; }));
    focusBack(listEl, "li.conv-row", "data-number", mark);
  }

  // ---- Task 56: context menu of a conversation (right-click, ContextMenu / Shift+F10, long-press, the "more" button) ----
  function convSpec(address, btn) {
    var c = convs.filter(function (x) { return x.address === address; })[0];
    if (!c) { return null; }
    return { items: M.convMenuItems(c), label: "Conversation actions",
             restore: function () { return (btn && document.body.contains(btn)) ? btn : convLink(address); },
             onSelect: function (item, anchor) { convAction(address, M.parseAction(item.id), anchor); } };
  }
  function convAction(address, act, anchor) {
    if (!act) { return; }
    if (act.type === "read") { markRead(address, true); SG.announce("Marked as read"); }
    else { askBulk(address, act, anchor); }
  }
  Menu.delegate(listEl, "li.conv-row", function (row) { return convSpec(row.getAttribute("data-number"), null); });

  // ---- read state: opening a conversation marks it read (debounced); "Mark all read" does it at once. The server keeps the marker. ----
  var readTimer = null;
  function markRead(address, force) {
    if (!address || (!force && !M.needsRead(convs, address))) { return; }
    var req = M.readRequest(address);
    convs = M.withRead(convs, address);
    renderList();
    SG.api(req.method, req.path, req.body).then(function (res) { if (!res.ok && res.status !== 0) { loadList(); } });
  }
  function markReadSoon(address) {
    window.clearTimeout(readTimer);
    if (!address) { return; }
    readTimer = window.setTimeout(function () {
      if (address === number && document.visibilityState !== "hidden") { markRead(address, false); }
    }, 700);
  }

  // ---- Task 60: the delete confirms are popovers where the user acted (popmodel.js decides where; <= 600 px a bottom sheet) ----
  function vpSize() { return { w: document.documentElement.clientWidth || window.innerWidth, h: window.innerHeight }; }
  function anchorOf(ev, el) {       // the anchor of a click on a control: the pointer, or (keyboard, detail 0) the control itself
    var pointed = !!ev && ev.detail > 0;
    return P.anchorFrom({ x: pointed ? ev.clientX : undefined, y: pointed ? ev.clientY : undefined, via: pointed ? "pointer" : "key",
                          rect: el && el.getBoundingClientRect ? el.getBoundingClientRect() : null });
  }
  function popAt(panel, anchor) {      // shows `panel` (also re-places it when its text changed)
    var s = panel.style, sheet = P.isSheet(vpSize());
    panel.hidden = false;
    panel.classList.toggle("sheet", sheet);
    s.visibility = "hidden"; s.left = s.top = s.width = s.maxHeight = "";
    if (!sheet) {
      var r = panel.getBoundingClientRect(), pl = P.place(anchor, { w: r.width, h: r.height }, vpSize());
      s.left = pl.left + "px"; s.top = pl.top + "px"; s.width = pl.width + "px"; s.maxHeight = pl.maxHeight + "px";
    }
    s.visibility = "";
  }
  function trapTab(panel, ok, no) {      // focus stays in the open confirm: Tab / Shift+Tab cycle its two buttons
    panel.addEventListener("keydown", function (ev) {
      if (ev.key !== "Tab") { return; }
      var list = [no, ok].filter(function (b) { return !b.hidden && !b.disabled; }), at = list.indexOf(document.activeElement);
      if (!list.length) { return; }
      ev.preventDefault();
      list[(at + (ev.shiftKey ? -1 : 1) + list.length) % list.length].focus();
    });
  }

  // ---- bulk delete (Task 56): a dry run first shows the counts, then the confirm panel; the phone's own copy is never touched ----
  var bulk = { id: 0, address: null, action: null, ready: false, from: null };
  var bpanel = $("convdel-panel"), bOk = $("convdel-confirm"), bNo = $("convdel-cancel");
  function askBulk(address, act, anchor) {
    var id = ++bulk.id, name = lookup(address) || address;
    anchor = anchor || P.anchorFrom({ rect: (convLink(address) || listEl).getBoundingClientRect() });
    bulk = { id: id, address: address, action: act, ready: false, from: convLink(address) };
    $("convdel-title").textContent = M.bulkTitle(act);
    $("convdel-text").textContent = "Counting the messages for " + SG.clean(name) + "...";
    bOk.hidden = true; popAt(bpanel, anchor);
    bNo.focus();
    var req = M.bulkRequest(address, act, true);
    SG.api(req.method, req.path, req.body).then(function (res) {
      if (bulk.id !== id) { return; }
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not count the messages: " + SG.errorText(res)); } closeBulk(true); return; }
      $("convdel-text").textContent = M.bulkCopy(SG.clean(name), res.data);
      SG.announce($("convdel-text").textContent);
      bulk.ready = res.data.deleted > 0;
      bOk.hidden = !bulk.ready;
      popAt(bpanel, anchor);       // the text changed: place it again (Cancel keeps the focus, so a double click cannot confirm)
    });
  }
  function closeBulk(focus) {
    var from = bulk.from, addr = bulk.address;
    bulk = { id: bulk.id + 1, address: null, action: null, ready: false, from: null };
    bpanel.hidden = true;
    window.setTimeout(flush, 0);
    if (!focus) { return; }
    var t = (from && document.body.contains(from)) ? from : (addr && convLink(addr)) || listEl.querySelector("a");
    if (t) { t.focus(); }
  }
  trapTab(bpanel, bOk, bNo);
  bNo.addEventListener("click", function () { closeBulk(true); });
  bOk.addEventListener("click", function () {
    if (!bulk.ready) { return; }
    var id = bulk.id, address = bulk.address, req = M.bulkRequest(address, bulk.action, false);
    SG.setBusy(bOk, true, "Deleting the messages");
    SG.api(req.method, req.path, req.body).then(function (res) {
      SG.setBusy(bOk, false);
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not delete the messages: " + SG.errorText(res)); } return; }
      if (bulk.id === id) { closeBulk(false); }
      var msg = M.bulkDone(res.data);
      SG.flash(msg, "ok"); SG.announce(msg);
      if (number === address) { resetThread(); }
      loadList().then(function () {
        if (number === address && !convs.some(function (c) { return c.address === address; })) { show("", true); }
        var t = convLink(address) || listEl.querySelector("a");
        if (t && number !== address) { t.focus(); }
      });
    });
  });

  // ---- Task 60: drag a conversation row onto the trash zone = "Delete all" with the same confirm (askBulk). Mouse-like pointers only;
  // keyboard and touch users keep the context menu / the "more" button. A drop opens the confirm and never deletes by itself. ----
  var trash = $("conv-trash"), keys = D.createKeys(), drag = D.IDLE, dropped = false, downOnControl = false, dragRow = null;
  function dragOn() { return !!(window.matchMedia && D.dragCapable({ hover: window.matchMedia("(hover: hover)").matches, finePointer: window.matchMedia("(pointer: fine)").matches })); }
  function dragStep(ev) {
    var r = D.step(drag, ev);
    drag = r.state;
    if (r.announce) { SG.announce(r.announce); }
    trash.hidden = !r.zone;
    trash.classList.toggle("over", drag.phase === "over" && drag.ok);
    trash.classList.toggle("blocked", drag.phase === "over" && !drag.ok);
    return r;
  }
  function dragEnd() {
    if (dragRow) { dragRow.classList.remove("dragging"); dragRow = null; }
    root.classList.remove("is-dragging");
    flush();
  }
  listEl.addEventListener("pointerdown", function (ev) { downOnControl = !!(ev.target.closest && ev.target.closest(".icon-btn")); }, true);
  document.addEventListener("pointerup", function () { downOnControl = false; }, true);
  listEl.addEventListener("dragstart", function (ev) {
    var row = ev.target.closest ? ev.target.closest("li.conv-row") : null;
    if (!row || !ev.dataTransfer || !D.canStart({ onControl: downOnControl, confirmOpen: !!bulk.address || !!del.id })) { ev.preventDefault(); return; }
    var address = row.getAttribute("data-number"), conv = convs.filter(function (c) { return c.address === address; })[0];
    var p = D.payload(keys.keyFor(address)), rect = row.getBoundingClientRect();
    ev.dataTransfer.clearData();                 // only our own type: no link URL, no text
    ev.dataTransfer.setData(p.type, p.data);
    ev.dataTransfer.effectAllowed = "move";
    if (ev.dataTransfer.setDragImage) { ev.dataTransfer.setDragImage(row, Math.max(0, ev.clientX - rect.left), Math.max(0, ev.clientY - rect.top)); }
    dragRow = row; dropped = false;
    window.setTimeout(function () {        // after the browser took its drag image: the row gets its dragging look, the trash slides in
      if (!dragRow) { return; }
      row.classList.add("dragging"); root.classList.add("is-dragging");
      dragStep({ type: "start", key: p.data, ok: D.canDelete(conv) });
    }, 0);
  });
  listEl.addEventListener("dragend", function () { dragStep({ type: "end", dropped: dropped }); dragEnd(); });
  trash.addEventListener("dragenter", function (ev) { if (D.acceptsDrop(ev.dataTransfer && ev.dataTransfer.types)) { ev.preventDefault(); dragStep({ type: "enter" }); } });
  trash.addEventListener("dragover", function (ev) {
    if (!D.acceptsDrop(ev.dataTransfer && ev.dataTransfer.types)) { return; }
    if (drag.phase === "drag") { dragStep({ type: "enter" }); }
    ev.preventDefault();
    ev.dataTransfer.dropEffect = drag.ok ? "move" : "none";
  });
  trash.addEventListener("dragleave", function (ev) {       // moving onto the icon inside the zone also fires a leave: ignore those
    if (!D.hit(trash.getBoundingClientRect(), ev.clientX, ev.clientY)) { dragStep({ type: "leave" }); }
  });
  trash.addEventListener("drop", function (ev) {
    if (!D.acceptsDrop(ev.dataTransfer && ev.dataTransfer.types)) { return; }
    ev.preventDefault();
    var address = keys.addressFor(D.readKey(ev.dataTransfer.types, function (t) { return ev.dataTransfer.getData(t); }));
    var r = dragStep({ type: "drop" });
    dropped = true; dragEnd();
    if (r.confirm && address && keys.addressFor(r.confirm) === address && convs.some(function (c) { return c.address === address; })) {
      askBulk(address, M.parseAction("delete-all"), P.anchorFrom({ x: ev.clientX, y: ev.clientY, via: "pointer" }));
    }
  });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && drag.phase !== "idle") { dragStep({ type: "cancel" }); dragEnd(); } });

  // ---- stars ----
  function toggleStar(entry) {
    var on = !entry.starred, req = M.starRequest(entry.id, on);
    entries = M.setStarred(entries, entry.id, on);
    render();
    focusRow(entry.id);
    SG.api(req.method, req.path).then(function (res) {
      if (res.ok) { SG.announce(on ? "Message starred" : "Star removed"); return; }
      entries = M.setStarred(entries, entry.id, !on);
      render();
      if (res.status !== 0) { SG.flash("Could not " + (on ? "star" : "remove the star from") + " the message: " + SG.errorText(res)); }
    });
  }
  function rowOf(id) {
    var lis = threadEl.querySelectorAll("li.msg");
    for (var i = 0; i < lis.length; i++) { if (lis[i].getAttribute("data-id") === id) { return lis[i]; } }
    return null;
  }
  function focusRow(id) { var li = rowOf(id); if (li) { li.focus(); } }
  function msgSpec(id, btn) {
    var entry = entries.filter(function (e) { return e.id === id; })[0];
    if (!entry) { return null; }
    return { items: M.msgMenuItems(entry), label: "Message actions",
             restore: function () { return (btn && document.body.contains(btn)) ? btn : rowOf(id); },
             onSelect: function (item, anchor) {
               if (item.id === "star") { toggleStar(entry); }
               else if (item.id === "delete") { var li = rowOf(id); askDelete(id, li && li.querySelector(".msg-del"), anchor); }
             } };
  }
  Menu.delegate(threadEl, "li.msg", function (row) { return msgSpec(row.getAttribute("data-id"), null); });

  function loadList() {
    return SG.api("GET", "/api/v1/conversations").then(function (res) {
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not load conversations: " + SG.errorText(res)); } return; }
      convs = res.data.conversations || [];
      // an inbound message arrived in the open conversation: it is read at once (no badge flashes up), the server is told
      if (number && document.visibilityState !== "hidden" && M.needsRead(convs, number)) { markRead(number, true); } else { renderList(); }
    });
  }

  // ---- thread ----
  function renderHead() {
    var name = lookup(number);
    $("peer").textContent = SG.clean(name || number);
    var sub = $("peer-sub");
    sub.textContent = name ? SG.clean(number) : "";
    sub.hidden = !name;
  }

  function bubble(m) {
    var meta = SG.el("div", { class: "meta" });
    if (T.isJob(m)) {
      var s = T.statusInfo(m);
      meta.appendChild(SG.el("span", { class: "job-status " + s.state }, SG.icon(s.icon), " ", SG.el("span", { class: "job-label", text: SG.clean(s.label) })));
      meta.appendChild(document.createTextNode(" - "));
    }
    meta.appendChild(SG.el("time", { datetime: new Date(m.ts_ms).toISOString(), title: M.fullStamp(m.ts_ms), text: M.timeOfDay(m.ts_ms) }));
    if (m.starred) { meta.appendChild(SG.el("span", { class: "msg-starred", role: "img", "aria-label": "Starred", title: "Starred" }, SG.icon("star"))); }
    // Task 56: icon-only "more" (opens the same menu as a right-click), Task 55: icon-only trash (hover/focus on a pointer device,
    // always shown on touch: app.css)
    var more = SG.iconButton({ icon: "more", label: "Message actions", kind: "subtle", cls: "msg-more",
      attrs: { "aria-haspopup": "menu", "aria-expanded": "false" },
      onclick: function (ev) { Menu.openFromButton(ev.currentTarget, msgSpec(m.id, more), ev); } });
    meta.appendChild(more);
    meta.appendChild(SG.iconButton({ icon: "trash", label: "Delete message", kind: "subtle", cls: "msg-del",
      onclick: function (ev) { askDelete(m.id, ev.currentTarget, anchorOf(ev, ev.currentTarget)); } }));
    var mms = window.SGMms ? window.SGMms.decorate(m, window.SGAttach.sender(m, lookup)) : null;     // MMS: subject, group line, attachments
    return SG.el("li", { class: T.cssClass(m) + (m.starred ? " starred" : "") + (mms ? " mms" : ""), "data-id": m.id, tabindex: "-1" }, mms && mms.head,
      SG.el("div", { class: "body", text: SG.clean(m.body) }), mms && mms.attachments, meta);
  }

  // ---- delete one message (Task 55): confirm panel, then DELETE; the phone's own copy is never touched ----
  var del = { id: null, btn: null }, panel = $("msgdel-panel"), delOk = $("msgdel-confirm"), delNo = $("msgdel-cancel");
  function marked() { Array.prototype.forEach.call(threadEl.querySelectorAll("li.msg"), function (li) { li.classList.toggle("del-target", li.getAttribute("data-id") === del.id); }); }
  function askDelete(id, btn, anchor) {
    del.id = id; del.btn = btn;
    anchor = anchor || P.anchorFrom({ rect: (rowOf(id) || threadEl).getBoundingClientRect() });
    $("msgdel-text").textContent = M.deleteCopy(entries.filter(function (e) { return e.id === id; })[0]);   // a starred one says so
    popAt(panel, anchor); marked(); delNo.focus();
  }
  function closeDelete(focus) {
    var id = del.id, b = del.btn;
    del.id = null; del.btn = null; panel.hidden = true; marked();
    window.setTimeout(flush, 0);
    if (!focus) { return; }
    if (!b || !document.body.contains(b)) {            // the thread was redrawn meanwhile: find the same message's button again
      b = id ? threadEl.querySelector('li[data-id="' + id + '"] .msg-del') : null;
    }
    (b || $("peer")).focus();
  }
  function gone(id) {      // one entry left the thread (deleted here, or in another tab): drop it, fix the list, keep the view
    var had = entries.length;
    entries = M.removeEntry(entries, id);
    if (entries.length === had) { return; }
    convs = M.afterDelete(convs, number, entries, !!older);
    renderList();
    render("bottom");
  }
  trapTab(panel, delOk, delNo);
  delNo.addEventListener("click", function () { closeDelete(true); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") { return; }
    if (del.id) { closeDelete(true); } else if (bulk.address) { closeBulk(true); }
  });
  delOk.addEventListener("click", function () {
    var id = del.id, req = id && M.deleteRequest(id);
    if (!req) { return; }
    SG.setBusy(delOk, true, "Deleting the message");
    SG.api(req.method, req.path, req.body).then(function (res) {
      SG.setBusy(delOk, false);
      if (!res.ok && res.status !== 404) { if (res.status !== 0) { SG.flash("Could not delete the message: " + SG.errorText(res)); } return; }
      var here = number;       // the live event (another tab, or this very deletion) may already have closed the panel / dropped the entry
      if (del.id === id) { closeDelete(false); }
      gone(id);
      if (res.ok) { SG.flash(M.DELETED_FLASH, "ok"); SG.announce(M.DELETED_FLASH); }
      if (number !== here) { return; }
      if (!entries.length && !older) { show("", true); } else { $("peer").focus(); }
      loadList();
    });
  });

  function resetThread() {       // rebuild the open thread from the newest page (the merge of a refresh never removes anything)
    if (!number) { return; }
    gen++; again = false; loading = null; entries = []; older = null; sig = null;
    loadNewest();
  }

  // Redraw only when something drawn changed. keepFrom: "bottom" keeps the view pinned to the newest message when it was there
  // (or on the first draw); "earlier" keeps the same messages in view after older ones were put above them.
  function reconcile(parent, want) {
    var keep = new Set(want);
    Array.prototype.slice.call(parent.childNodes).forEach(function (n) { if (!keep.has(n)) { parent.removeChild(n); } });
    var cur = parent.firstChild;
    want.forEach(function (n) { if (n === cur) { cur = cur.nextSibling; } else { parent.insertBefore(n, cur); } });
  }
  function render(mode) {
    var s = number + "|" + M.signature(entries);
    $("thread-empty").hidden = entries.length > 0;
    $("load-earlier-row").hidden = !older;
    if (s === sig) { return; }
    if (held()) { threadStale = true; staleMode = mode; defer(); return; }       // Task 61: drawn when the menu / confirm closes
    threadStale = false;
    var first = sig === null, wasBottom = first || scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 80;
    var oldHeight = scrollEl.scrollHeight, mark = focusMark(threadEl, "li.msg", "data-id");
    var newest = entries.length ? entries[entries.length - 1].id : null;
    sig = s;
    // Reconcile instead of rebuilding: a bubble whose own signature is unchanged keeps its DOM node, so a playing <video> or
    // <audio> (and a decoded image, a text selection) survives a refresh. Reused nodes are never re-inserted (a media element
    // that is removed from the document pauses), only new ones are put between them.
    var have = {};
    Array.prototype.forEach.call(threadEl.querySelectorAll("li.msg"), function (li) { have[li.getAttribute("data-id")] = li; });
    var want = [];
    M.groupByDay(entries, Date.now()).forEach(function (g) {
      want.push(SG.el("li", { class: "day-head" }, SG.el("h3", { text: g.label })));
      g.items.forEach(function (m) {
        var k = M.entrySignature(m), li = have[m.id];
        if (!li || li.sgSig !== k) { li = bubble(m); li.sgSig = k; }
        want.push(li);
      });
    });
    reconcile(threadEl, want);
    marked();
    focusBack(threadEl, "li.msg", "data-id", mark);
    if (mode === "earlier") { scrollEl.scrollTop += scrollEl.scrollHeight - oldHeight; }
    else if (wasBottom) { scrollEl.scrollTop = scrollEl.scrollHeight; newMsgs(false); }
    else if (!first && newest !== lastId) { newMsgs(true); }          // scrolled up: not moved, a button offers the jump
    lastId = newest;
  }
  // "New messages" jump button (Task 61): shown when something new arrived while the user is reading further up.
  var lastId = null, newBtn = $("new-msgs"), newRow = $("new-msgs-row");
  function newMsgs(on) {
    if (on && newRow.hidden) { SG.announce("New messages below"); }
    newRow.hidden = !on;
  }
  newBtn.addEventListener("click", function () { scrollEl.scrollTop = scrollEl.scrollHeight; newMsgs(false); $("peer").focus(); });
  scrollEl.addEventListener("scroll", function () { if (scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 80) { newMsgs(false); } });

  function fetchPage(cursor) {
    var q = "?conversation=" + encodeURIComponent(number) + "&order=desc&limit=" + M.PAGE + (cursor ? "&after=" + encodeURIComponent(cursor) : "");
    return SG.api("GET", "/api/v1/messages" + q).then(function (res) {
      if (!res.ok) { if (res.status !== 0) { SG.flash("Could not load messages: " + SG.errorText(res)); } return null; }
      return res.data;
    });
  }

  // The newest page: the first read of a thread, and every refresh (live event / poll). It is merged by id into what is already
  // shown, so earlier pages stay and a job's changing state updates in place.
  function loadNewest() {
    if (!number) { return Promise.resolve(); }
    if (loading) { again = true; return loading; }
    var g = gen;
    loading = fetchPage(null).then(function (data) {
      if (g !== gen || !data) { return; }
      var known = {};
      entries.forEach(function (e) { known[e.id] = true; });
      var gap = entries.length && data.next_cursor && !data.messages.some(function (e) { return known[e.id]; });
      if (!entries.length || gap) { entries = []; older = data.next_cursor; }     // first read, or more than a page arrived meanwhile
      entries = M.merge(entries, data.messages);
      render("bottom");
    }).then(function () { loading = null; if (again) { again = false; loadNewest(); } }, function () { loading = null; });
    return loading;
  }

  function loadEarlier() {
    if (!older) { return; }
    var g = gen, btn = $("load-earlier");
    SG.setBusy(btn, true, "Loading earlier messages");
    fetchPage(older).then(function (data) {
      SG.setBusy(btn, false);
      if (g !== gen || !data) { return; }
      older = data.next_cursor;
      entries = M.merge(entries, data.messages);
      render("earlier");
    });
  }

  // ---- selection / history ----
  // H1: the composer (text, subject, staged attachments) belongs to the conversation it was typed in. Leaving a conversation parks its
  // draft; opening one brings back its own (or an empty composer). Nothing is carried from one conversation to another.
  var drafts = window.SGDraft.create({ isEmpty: window.SGMms.isEmpty });
  function swapDraft(from, to) {
    if (from === to) { return; }
    var out = window.SGMms.swap(to ? drafts.take(to) : null, to);
    if (from) { drafts.save(from, out); }
  }
  function show(n, push) {
    gen++; again = false;
    swapDraft(number, n);
    number = n; entries = []; older = null; sig = null;
    if (del.id) { closeDelete(false); }
    Menu.close(false);
    SG.clear(threadEl);
    var open = !!n;
    $("conv-open").hidden = !open;
    $("conv-none").hidden = open;
    root.setAttribute("data-view", open ? "thread" : "list");
    if (push) { window.history.pushState({ n: n }, "", M.pathFor(n)); }
    lastId = null; newMsgs(false);
    renderList(true);
    if (open) {
      renderHead();
      $("thread-empty").hidden = true; $("load-earlier-row").hidden = true;
      loading = null;
      loadNewest();
      markReadSoon(n);
      if (narrow()) { $("peer").focus(); }
    }
  }

  listEl.addEventListener("click", function (ev) {
    var a = ev.target.closest ? ev.target.closest("a.conv-item") : null;
    if (!a || ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) { return; }   // modified clicks open the link itself
    ev.preventDefault();
    if (a.getAttribute("data-number") !== number) { show(a.getAttribute("data-number"), true); }
    else { root.setAttribute("data-view", "thread"); }
  });
  $("conv-back").addEventListener("click", function () { show("", true); var first = listEl.querySelector("a"); if (first && narrow()) { first.focus(); } });
  $("load-earlier").addEventListener("click", loadEarlier);
  window.addEventListener("popstate", function () { show(M.numberFromPath(window.location.pathname), false); });

  // ---- contacts: a name for a number when the phone's contacts are synced (kept in page memory only, as on the Messages page) ----
  var store = C.createStore({ fetchPage: function (q) { return SG.api("GET", "/api/v1/contacts" + q); } });
  store.onChange(function () {
    lookup = M.nameIndex(store.contacts());
    renderList();
    if (number) { renderHead(); }
  });
  store.ensureLoaded();

  window.SGCompose.mount(window.SGMms.composeOptions({ number: function () { return number; }, onJob: function () { loadNewest(); loadList(); } }));
  // MMS: drop files on the open thread or on a conversation row (opens it with the files attached), lightbox over the thread
  window.SGMms.mount({ number: function () { return number; }, entries: function () { return entries; }, list: listEl,
                       lookup: function (n) { return lookup(n); },
                       open: function (n) { if (n !== number) { show(n, true); } else { root.setAttribute("data-view", "thread"); } } });

  // ---- live: message.new (phone upload) and job.updated (queued/leased/sent/delivered/failed) re-read the list and the open
  // thread through the API. Without EventSource SG.live.on is a no-op: jobs in flight are polled every 4 s, the rest on the slow
  // safety poll.
  var lastLoad = Date.now();
  function refresh() { lastLoad = Date.now(); loadList(); loadNewest(); }
  var soon = SG.live.debounce(refresh, 300, undefined, 2000);        // a history burst converges: at least every 2 s while events keep coming
  // message.updated: the last part of a received MMS arrived (ids only); it goes through the same refresh, which re-reads the
  // newest page (attachments included) and redraws the bubbles whose attachment state changed.
  ["message.new", "job.updated", "message.updated"].forEach(function (t) { SG.live.on(t, soon); });
  SG.live.on("contacts.changed", function () { store.reload(); });
  document.addEventListener("visibilitychange", function () { if (document.visibilityState !== "hidden") { markReadSoon(number); soon(); } });
  // Task 55: a deletion in another tab. The newest-page merge never removes anything, so drop the entry here; `resync` (events
  // missed) rebuilds the open thread from the newest page instead, for the same reason.
  SG.live.on("message.deleted", function (d) { if (d && d.id) { if (del.id === d.id) { closeDelete(false); } gone(d.id); } soon(); });
  // Task 56: read state / bulk delete / star changed (here or in another tab). A star is patched in place; a bulk delete rebuilds the
  // open thread; anything else re-reads the list and the newest page.
  SG.live.on("conversation.updated", function (d) {
    if (d && d.reason === "starred" && d.id) { entries = M.setStarred(entries, d.id, !!d.starred); render(); return; }
    if (d && d.reason === "deleted") { resetThread(); }
    soon();
  });
  SG.live.on("resync", function () {
    if (number) { gen++; again = false; loading = null; entries = []; older = null; sig = null; }
    soon();
  });
  SG.live.on("contacts.synced", function () { store.reload(); });
  SG.poll(function () { if (SG.live.pollDue(lastLoad)) { refresh(); } }, 5000);      // Task 50: 15 s while the stream is down, 60 s healthy
  SG.poll(function () { if (T.hasActive(entries)) { loadNewest(); } }, 4000);

  loadList();
  show(document.body.dataset.number || M.numberFromPath(window.location.pathname), false);
})();
