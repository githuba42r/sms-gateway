"use strict";
// Pictures in the popup (roadmap E1) end to end with the fake DOM: popup.html's scripts run in a vm context against fake storage,
// IndexedDB, a fake canvas / createImageBitmap / clipboard and a scripted server. Attach, paste (event and button), drop, remove,
// the size summary, Send (upload each picture, then the message with the ids), the busy state, Ctrl+Enter, the reply box and the
// error sentences.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { fakeIndexedDB, fakeStorage, fakeDocument } = require("./fakes.js");
const P = require("../src/pictures.js");

const SRC = path.join(__dirname, "..", "src");
const S = "https://sms.example.com";
const tick = (ms) => new Promise((ok) => setTimeout(ok, ms || 2));
async function until(fn, what) { for (let i = 0; i < 500; i++) { if (fn()) { return; } await tick(2); } assert.fail("timed out: " + what); }

const PHONE = { id: "d1", name: "Pixel", status: "active", is_default: true, default_sim: 1, caps: ["mms_recv", "mms_send"],
  sims: [{ subscription_id: 1, label: "Main", number: "+61400000009", is_default: true, mms_max_bytes: 600000 }] };
const png = (name, w, h) => Object.assign(new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1, 2, 3])], name || "shot.png", { type: "image/png" }), { dims: [w || 4000, h || 3000] });

function makeServer() {
  const srv = { devices: [PHONE], calls: [], uploads: [], sends: [], uploadGate: null, sendAnswers: [], uploadAnswers: [] };
  srv.fetch = async (url, init) => {
    const u = new URL(url), h = init.headers || {};
    srv.calls.push({ method: init.method, path: u.pathname + u.search });
    assert.ok(h["X-Key-Signature"], "every request carries the key proof");
    const json = (status, body) => ({ ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body });
    if (u.pathname === "/api/v1/devices") { return json(200, { devices: srv.devices }); }
    if (u.pathname === "/api/v1/contacts") { return json(200, { contacts: [], synced: {}, next_cursor: null }); }
    if (u.pathname === "/api/v1/events") { return json(403, { error: "extension_token_route_not_allowed" }); }
    if (u.pathname === "/api/v1/conversations") { return json(200, { conversations: [] }); }
    if (u.pathname === "/api/v1/messages" && init.method === "GET") { return json(200, { messages: [], next_cursor: null }); }
    if (u.pathname === "/api/v1/attachments" && init.method === "POST") {
      if (srv.uploadGate) { await srv.uploadGate; }
      srv.uploads.push({ type: h["Content-Type"], name: h["X-Filename"] || null, size: init.body.length, raw: init.body instanceof Uint8Array });
      const a = srv.uploadAnswers.shift();
      if (a) { return json(a[0], a[1]); }
      return json(201, { id: "att" + srv.uploads.length, content_type: h["Content-Type"], size: init.body.length, expires_ts: 1 });
    }
    if (u.pathname === "/api/v1/messages" && init.method === "POST") {
      srv.sends.push(JSON.parse(init.body));
      const a = srv.sendAnswers.shift();
      if (a) { return json(a[0], a[1]); }
      return json(202, { jobs: [{ id: "j" + srv.sends.length, to_masked: "+*********678", state: "queued" }] });
    }
    return json(404, { error: "not_found" });
  };
  return srv;
}

// A canvas that "encodes" a w x h JPEG at quality q as w*h*q/4 bytes, and a createImageBitmap that knows each file's size.
function fakeCanvas() {
  const c = { width: 0, height: 0, getContext: () => ({ fillRect() {}, drawImage() {} }),
    toBlob(cb, type, q) { setTimeout(() => cb(new Blob([new Uint8Array(Math.round((c.width * c.height * q) / 4))], { type })), 0); },
    toDataURL() { return "data:image/jpeg;base64,cHJldmlldw" + c.width; } };
  return c;
}

// One popup over a profile (shared IndexedDB and storage.local).
function boot(srv, opts, idb, local) {
  const html = fs.readFileSync(path.join(SRC, "popup.html"), "utf8");
  const document = fakeDocument(html), winListeners = {};
  document.make = (t) => (t === "canvas" ? fakeCanvas() : null);
  const storage = fakeStorage(local, {});
  storage.onChanged = { addListener() {} };
  const chrome = { storage, permissions: { contains: (o, cb) => cb(true) }, tabs: { create() {} }, runtime: { getURL: (x) => x, openOptionsPage() {} } };
  const win = {
    document, chrome, indexedDB: idb, crypto: globalThis.crypto, fetch: srv.fetch, console, navigator: { clipboard: opts.clipboard },
    TextEncoder, TextDecoder, URL, URLSearchParams, AbortController, ReadableStream, DOMException, btoa, atob, setTimeout, clearTimeout, Date, Math, JSON, Promise,
    Blob, File, Uint8Array, ArrayBuffer,
    createImageBitmap: async (f) => { if (opts.undecodable) { throw new Error("bad"); } const d = f.dims || [800, 600]; return { width: d[0], height: d[1], close() {} }; },
    addEventListener: (t, f) => { (winListeners[t] = winListeners[t] || []).push(f); }, close() {}
  };
  win.window = win; win.self = win;
  vm.createContext(win);
  for (const m of html.matchAll(/<script src="([a-z]+\.js)"><\/script>/g)) { vm.runInContext(fs.readFileSync(path.join(SRC, m[1]), "utf8"), win, { filename: m[1] }); }
  return { win, $: (id) => document.getElementById(id), document, local, winListeners };
}
// A profile signed in once (key in IndexedDB, token in storage.local), then the popup opened over it with its phones loaded.
async function signedIn(srv, opts) {
  opts = opts || {};
  const idb = fakeIndexedDB(), local = {};
  const k = await boot(srv, opts, idb, local).win.SGKeystore.newKey();
  Object.assign(local, { server: S, token: "smsgw_p", token_id: "tk1", bound: true, thumbprint: k.thumbprint });
  const p = boot(srv, opts, idb, local);
  await until(() => srv.calls.some((c) => c.path === "/api/v1/devices"), "devices loaded");
  await tick(10);
  return p;
}
const chips = (p, id) => p.$(id || "pics").children;
const status = (p) => p.$("status").textContent;
const removeBtn = (li) => li.children[li.children.length - 1];

test("popup pictures: the Send tab and the reply box have the icon buttons, a picture-only file input and a summary", () => {
  const h = fs.readFileSync(path.join(SRC, "popup.html"), "utf8");
  for (const [a, pa, f] of [["attach", "paste-pic", "pic-file"], ["reply-attach", "reply-paste", "reply-file"]]) {
    const b = new RegExp('<button id="' + a + '"([^>]*)>([^<]*)</button>').exec(h), c = new RegExp('<button id="' + pa + '"([^>]*)>([^<]*)</button>').exec(h);
    assert.ok(b && c, a);
    assert.match(b[1], /aria-label="Attach picture" title="Attach picture"/);
    assert.match(c[1], /aria-label="Paste picture from clipboard" title="Paste picture from clipboard"/);
    for (const x of [b, c]) { assert.ok(!/[A-Za-z]/.test(x[2]), "icon only"); assert.match(x[1], /type="button"/); }
    const i = new RegExp('<input id="' + f + '"([^>]*)>').exec(h);
    assert.match(i[1], /type="file" accept="image\/jpeg,image\/png,image\/gif,image\/webp" multiple hidden/);
  }
  assert.ok(h.indexOf('src="pictures.js"') > 0 && h.indexOf('src="pictures.js"') < h.indexOf('src="popup.js"'));
  assert.match(h, /id="pics-summary" class="pic-sum" aria-live="polite"/);
  assert.match(h, /id="reply-summary" class="pic-sum" aria-live="polite"/);
});

test("popup pictures: Attach -> thumbnail + summary; Send uploads it raw, then sends the id; busy while sending; cleared after", async () => {
  const srv = makeServer();
  const p = await signedIn(srv);
  let clicked = 0;
  p.$("pic-file").addEventListener("click", () => { clicked++; });
  p.$("attach").onclick();
  assert.strictEqual(clicked, 1, "Attach opens the file picker");
  p.$("pic-file").files = [png("beach.png", 4000, 3000)];
  p.$("pic-file").fire("change");
  await until(() => chips(p).length === 1 && chips(p)[0].className === "pic ready", "fitted");
  const li = chips(p)[0];
  assert.strictEqual(li.children[0].tagName, "img");
  assert.match(li.children[0].src, /^data:image\/jpeg/);
  assert.strictEqual(li.children[0].alt, "beach.jpg");
  assert.strictEqual(removeBtn(li).getAttribute("aria-label"), "Remove picture");
  assert.strictEqual(removeBtn(li).getAttribute("title"), "Remove picture");
  assert.strictEqual(p.$("pics").hidden, false);
  // 1600x1200 at 0.85 = 408000 bytes fits 600000 - 2048: the first rung of the ladder
  assert.strictEqual(p.$("pics-summary").textContent, "1 picture, 400 KB of 586 KB (Main carrier limit)");
  assert.strictEqual(p.$("pic-file").value, "", "the picker is reset so the same file can be picked again");
  assert.strictEqual(srv.uploads.length, 0, "nothing is uploaded before Send");

  p.$("to").value = "+61412345678"; p.$("text").value = "";
  let open; srv.uploadGate = new Promise((ok) => { open = ok; });
  const run = p.$("send").onclick();
  await until(() => p.$("attach").disabled, "busy");
  assert.strictEqual(p.$("send").getAttribute("aria-busy"), "true");
  assert.strictEqual(p.$("paste-pic").disabled, true);
  assert.strictEqual(p.$("pics").getAttribute("aria-busy"), "true");
  assert.strictEqual(status(p), "Sending 1 picture…");
  open(); await run;
  assert.deepStrictEqual(srv.uploads, [{ type: "image/jpeg", name: "beach.jpg", size: 408000, raw: true }]);
  assert.deepStrictEqual(srv.sends, [{ to: "+61412345678", text: "", attachments: ["att1"] }]);
  assert.strictEqual(status(p), "Picture message queued for sending.");
  assert.strictEqual(chips(p).length, 0);
  assert.strictEqual(p.$("pics").hidden, true);
  assert.strictEqual(p.$("pics-summary").textContent, "");
  assert.strictEqual(p.$("attach").disabled, false);
  assert.strictEqual(p.$("send").getAttribute("aria-busy"), null);
});

test("popup pictures: paste event (Ctrl+V) of an image adds it; a text paste is left alone; Ctrl+Enter sends", async () => {
  const srv = makeServer();
  const p = await signedIn(srv);
  const textPaste = p.document.fire("paste", { clipboardData: { files: [], items: [{ kind: "string", type: "text/plain" }] } });
  assert.ok(!textPaste.defaultPrevented, "text pastes normally");
  const ev = p.document.fire("paste", { clipboardData: { files: [png("image.png", 800, 600)], items: [] } });
  assert.ok(ev.defaultPrevented);
  await until(() => chips(p).length === 1 && chips(p)[0].className === "pic ready", "pasted");
  const items = p.document.fire("paste", { clipboardData: { files: [], items: [{ kind: "file", type: "image/png", getAsFile: () => png("x.png", 800, 600) }] } });
  assert.ok(items.defaultPrevented);
  await until(() => chips(p).length === 2 && chips(p)[1].className === "pic ready", "pasted from items");
  p.$("to").value = "+61412345678"; p.$("text").value = "look";
  p.$("text").fire("keydown", { key: "Enter", ctrlKey: true });
  await until(() => srv.sends.length === 1, "sent");
  assert.deepStrictEqual(srv.sends[0], { to: "+61412345678", text: "look", attachments: ["att1", "att2"] });
  assert.strictEqual(srv.uploads.length, 2);
});

test("popup pictures: the Paste picture button reads the clipboard; unsupported, refused and empty clipboards say what to do", async () => {
  const srv = makeServer();
  const reads = [];
  const clipboard = { read: async () => { const r = reads.shift(); if (r instanceof Error) { throw r; } return r; } };
  const p = await signedIn(srv, { clipboard });
  reads.push([{ types: ["text/html", "image/png"], getType: async (t) => new Blob([new Uint8Array([1, 2])], { type: t }) }]);
  await p.$("paste-pic").onclick();
  await until(() => chips(p).length === 1 && chips(p)[0].className === "pic ready", "clipboard picture");
  assert.strictEqual(chips(p)[0].children[0].alt, "pasted-picture.jpg");
  reads.push([{ types: ["text/plain"], getType: async () => new Blob(["hi"]) }]);
  await p.$("paste-pic").onclick();
  assert.strictEqual(status(p), P.NO_PICTURE);
  reads.push(Object.assign(new Error("no"), { name: "NotAllowedError" }));
  await p.$("paste-pic").onclick();
  assert.match(status(p), /did not allow.*Ctrl\+V/);
  assert.strictEqual(chips(p).length, 1);

  const q = await signedIn(makeServer(), { clipboard: {} });          // Firefox without clipboard.read(): only the paste event
  await q.$("paste-pic").onclick();
  assert.match(status(q), /cannot read pictures.*Ctrl\+V/);
  const r = await signedIn(makeServer(), { clipboard: undefined });
  await r.$("paste-pic").onclick();
  assert.match(status(r), /Ctrl\+V/);
});

test("popup pictures: drop onto the compose area adds pictures; dropped text is left alone; remove drops one and moves focus", async () => {
  const srv = makeServer();
  const p = await signedIn(srv);
  const zone = p.$("view-send");
  const over = zone.fire("dragover", { dataTransfer: { types: ["Files"], items: [{ kind: "file" }] } });
  assert.ok(over.defaultPrevented); assert.ok(zone.classList.contains("dropping"));
  const textDrop = zone.fire("drop", { dataTransfer: { types: ["text/plain"], files: [], items: [{ kind: "string" }] } });
  assert.ok(!textDrop.defaultPrevented);
  assert.ok(!zone.classList.contains("dropping"));
  const drop = zone.fire("drop", { dataTransfer: { types: ["Files"], files: [png("a.png", 800, 600), png("b.png", 800, 600)] } });
  assert.ok(drop.defaultPrevented);
  await until(() => chips(p).length === 2 && chips(p).every((li) => li.className === "pic ready"), "dropped");
  assert.match(p.$("pics-summary").textContent, /^2 pictures, /);
  removeBtn(chips(p)[0]).onclick();
  assert.strictEqual(chips(p).length, 1);
  assert.strictEqual(chips(p)[0].children[0].alt, "b.jpg");
  assert.strictEqual(p.document.activeElement, removeBtn(chips(p)[0]), "focus moves to the next remove button");
  assert.match(p.$("pics-summary").textContent, /^1 picture, /);
  removeBtn(chips(p)[0]).onclick();
  assert.strictEqual(p.document.activeElement, p.$("attach"), "then to Attach");
  assert.strictEqual(p.$("pics").hidden, true);
  // a file dropped elsewhere in the popup does not navigate it away
  const stray = { dataTransfer: { types: ["Files"] }, preventDefault() { this.prevented = true; } };
  p.winListeners.drop.forEach((f) => f(stray));
  assert.ok(stray.prevented);
  p.$("to").value = "+61412345678"; p.$("text").value = "only text";
  await p.$("send").onclick();
  assert.deepStrictEqual(srv.sends, [{ to: "+61412345678", text: "only text" }], "removed pictures never reach the server");
  assert.strictEqual(srv.uploads.length, 0);
});

test("popup pictures: refused types, too many, and pictures that cannot be read never become thumbnails", async () => {
  const srv = makeServer();
  const p = await signedIn(srv);
  p.$("pic-file").files = [new File(["x"], "clip.mp4", { type: "video/mp4" })];
  p.$("pic-file").fire("change");
  assert.strictEqual(status(p), "Only JPEG, PNG, GIF and WebP pictures can be sent.");
  p.$("pic-file").files = [new File(["x"], "IMG_1.HEIC", { type: "image/heic" })];
  p.$("pic-file").fire("change");
  assert.match(status(p), /HEIC/);
  assert.strictEqual(chips(p).length, 0);
  p.$("pic-file").files = Array.from({ length: 11 }, (_, i) => png("p" + i + ".png", 100, 100));
  p.$("pic-file").fire("change");
  assert.strictEqual(status(p), "Too many pictures: an MMS takes at most 10.");
  await until(() => chips(p).length === 10 && chips(p).every((li) => li.className === "pic ready"), "ten fitted");

  const q = await signedIn(makeServer(), { undecodable: true });
  q.$("pic-file").files = [png("broken.png")];
  q.$("pic-file").fire("change");
  await until(() => status(q) === "This picture could not be read.", "decode error");
  assert.strictEqual(chips(q).length, 0);
});

test("popup pictures: a phone without MMS sending, server refusals and the rate limit map to short messages", async () => {
  const srv = makeServer();
  srv.devices = [Object.assign({}, PHONE, { caps: ["mms_recv"] })];
  const p = await signedIn(srv);
  p.document.fire("paste", { clipboardData: { files: [png("a.png", 800, 600)] } });
  await until(() => chips(p).length === 1 && chips(p)[0].className === "pic ready", "fitted");
  p.$("to").value = "+61412345678";
  await p.$("send").onclick();
  assert.strictEqual(status(p), P.MSG_ENABLE);
  assert.match(status(p), /Settings.*MMS sending \(Beta\)/);
  assert.strictEqual(srv.uploads.length + srv.sends.length, 0, "refused before anything is uploaded");

  const s2 = makeServer();
  const q = await signedIn(s2);
  q.document.fire("paste", { clipboardData: { files: [png("a.png", 800, 600)] } });
  await until(() => chips(q).length === 1 && chips(q)[0].className === "pic ready", "fitted");
  q.$("to").value = "+61412345678";
  s2.sendAnswers.push([409, { error: "device_lacks_mms" }]);          // the phone turned it off since the popup opened
  await q.$("send").onclick();
  assert.strictEqual(status(q), P.MSG_ENABLE);
  assert.strictEqual(chips(q).length, 1, "kept for another try");
  s2.sendAnswers.push([429, { error: "rate_limited" }]);
  await q.$("send").onclick();
  assert.match(status(q), /Too many pictures sent\. Wait a minute/);
  assert.strictEqual(s2.uploads.length, 1, "an uploaded picture is not uploaded twice");
  s2.sendAnswers.push([422, { error: "unknown_attachment" }]);
  await q.$("send").onclick();
  assert.match(status(q), /expired.*Send again/);
  await q.$("send").onclick();
  assert.strictEqual(s2.uploads.length, 2, "after unknown_attachment the next Send uploads again");
  assert.deepStrictEqual(s2.sends.slice(-1)[0].attachments, ["att2"]);
  assert.strictEqual(status(q), "Picture message queued for sending.");

  q.document.fire("paste", { clipboardData: { files: [png("b.png", 800, 600)] } });
  await until(() => chips(q).length === 1 && chips(q)[0].className === "pic ready", "fitted again");
  s2.uploadAnswers.push([413, { error: "payload_too_large", detail: "max 2097152 bytes" }]);
  await q.$("send").onclick();
  assert.strictEqual(status(q), "Too large for MMS. Remove a picture or send fewer.");
  s2.uploadAnswers.push([403, { error: "mms_disabled" }]);
  await q.$("send").onclick();
  assert.strictEqual(status(q), "Picture messages are switched off on this server.");
});

test("popup pictures: over the carrier limit blocks Send with the reason; the summary says by how much", async () => {
  const srv = makeServer();
  srv.devices = [Object.assign({}, PHONE, { sims: [Object.assign({}, PHONE.sims[0], { mms_max_bytes: 60000 })] })];
  const p = await signedIn(srv);
  // each 400x300 at 0.85 = 25500 bytes; the third no longer fits what is left (even at 0.6, 18000) and cannot shrink further
  p.$("pic-file").files = [png("a.png", 400, 300), png("b.png", 400, 300), png("c.png", 400, 300)];
  p.$("pic-file").fire("change");
  await until(() => status(p) && chips(p).every((li) => li.className === "pic ready"), "fitted");
  assert.match(status(p), /^Too large for MMS/);
  assert.strictEqual(chips(p).length, 2);
  assert.strictEqual(p.$("pics-summary").textContent, "2 pictures, 52 KB of 59 KB (Main carrier limit)");
  p.$("text").value = "x".repeat(8000);
  p.$("text").fire("input");
  assert.match(p.$("pics-summary").textContent, /Over the limit by 1 KB$/);
  assert.strictEqual(p.$("pics-summary").className, "pic-sum over");
  p.$("to").value = "+61412345678";
  await p.$("send").onclick();
  assert.match(status(p), /^Too large for MMS: over the limit by 1 KB \(59 KB maximum\)/);
  assert.strictEqual(srv.uploads.length, 0);
});

test("popup pictures: the thread reply box attaches, drops and sends to the thread's number from the default phone", async () => {
  const srv = makeServer();
  const p = await signedIn(srv);
  const zone = p.$("view-thread");
  await openThreadVia(p, "+61400111222");
  zone.fire("drop", { dataTransfer: { types: ["Files"], files: [png("r.png", 800, 600)] } });
  await until(() => chips(p, "reply-pics").length === 1 && chips(p, "reply-pics")[0].className === "pic ready", "reply picture");
  assert.match(p.$("reply-summary").textContent, /^1 picture, /);
  assert.strictEqual(chips(p).length, 0, "the Send tab's pictures are separate");
  const ev = p.document.fire("paste", { clipboardData: { files: [png("s.png", 800, 600)] } });
  assert.ok(ev.defaultPrevented);
  await until(() => chips(p, "reply-pics").length === 2 && chips(p, "reply-pics")[1].className === "pic ready", "pasted into the reply");
  p.$("reply").value = "here";
  await p.$("reply-send").onclick();
  assert.deepStrictEqual(srv.sends, [{ to: "+61400111222", text: "here", attachments: ["att1", "att2"] }]);
  assert.strictEqual(chips(p, "reply-pics").length, 0);
  assert.strictEqual(p.$("reply").value, "");
  // pictures attached in one thread do not follow to another
  zone.fire("drop", { dataTransfer: { types: ["Files"], files: [png("t.png", 800, 600)] } });
  await until(() => chips(p, "reply-pics").length === 1, "attached");
  await openThreadVia(p, "+61400333444");
  assert.strictEqual(chips(p, "reply-pics").length, 0);
});

// Opens a thread through the list: the server lists that one conversation, its row is clicked.
async function openThreadVia(p, number) {
  const f = p.win.fetch;
  p.win.fetch = async (url, init) => {
    if (new URL(url).pathname === "/api/v1/conversations") {
      return { ok: true, status: 200, headers: { get: () => null }, json: async () => ({ conversations: [{ address: number, last_ts_ms: 1, count: 1 }] }) };
    }
    return f(url, init);
  };
  await p.$("tab-list").onclick();
  await until(() => p.$("convs").children.length === 1, "row");
  p.$("convs").children[0].children[0].onclick();
  await until(() => !p.$("view-thread").hidden && p.$("thread-title").textContent === number, "thread " + number);
  p.win.fetch = f;
}
