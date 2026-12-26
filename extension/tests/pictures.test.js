"use strict";
// pictures.js: the type/size/count checks, the sizing (the web app's, compared with the web helpers themselves), the message
// body and the error sentences.
const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const P = require("../src/pictures.js");
const WEB = path.join(__dirname, "..", "..", "server", "smsgw", "web", "static");
const WA = require(path.join(WEB, "attachmodel.js"));
const WF = require(path.join(WEB, "mmsfit.js"));

const file = (name, type, size, w, h) => ({ name, type, size, w: w || 0, h: h || 0 });
// A fake canvas world: decoding gives the file's own dimensions; a JPEG of w x h at quality q is w*h*q/4 bytes.
function fakeAdapter(log) {
  return {
    decode: (f) => (f.w ? Promise.resolve({ width: f.w, height: f.h }) : Promise.reject(new Error("bad"))),
    encode: (b, w, h, q) => { if (log) { log.push([w, h, q]); } return Promise.resolve({ size: Math.round((w * h * q) / 4), type: "image/jpeg" }); },
    pause: () => Promise.resolve(),
    release() {}
  };
}
const strip = (r) => ({ type: r.type, name: r.name, size: r.size, width: r.width, height: r.height });

test("same constants as the web app and the server defaults", () => {
  assert.strictEqual(P.OVERHEAD, WA.OVERHEAD);
  assert.strictEqual(P.MAX_ATTACHMENTS, WA.MAX_ATTACHMENTS);
  assert.strictEqual(P.FALLBACK_LIMIT, WA.FALLBACK_LIMIT);
  assert.deepStrictEqual(P.SIZES, WF.SIZES);
  assert.deepStrictEqual(P.QUALITIES, WF.QUALITIES);
  assert.strictEqual(P.MAX_UPLOAD, 2 * 1024 * 1024);
  assert.deepStrictEqual(P.TYPES, ["image/jpeg", "image/png", "image/gif", "image/webp"]);
  assert.strictEqual(P.ACCEPT, "image/jpeg,image/png,image/gif,image/webp");
});

test("types: pictures as the web app sees them; everything else refused", () => {
  const cases = [["image/jpeg", "a.jpg"], ["image/jpg", "a"], ["image/pjpeg", "a"], ["IMAGE/PNG; x=1", "a"], ["image/webp", "a"],
    ["image/gif", "a.gif"], ["", "photo.JPEG"], ["application/octet-stream", "x.webp"], ["", "x.heic"], ["image/heif", ""],
    ["image/avif", ""], ["", "x.gif"], ["", "noext"]];
  for (const [t, n] of cases) {
    assert.strictEqual(P.normType(t, n), WA.normType(t, n), t + " " + n);
    assert.strictEqual(P.kindOf(t, n), WA.kindOf(t, n), t + " " + n);
  }
  for (const [t, n] of [["video/mp4", "a.mp4"], ["audio/mpeg", "a.mp3"], ["text/vcard", "a.vcf"], ["text/plain", "a.txt"], ["image/svg+xml", "a.svg"], ["image/bmp", "a.bmp"]]) {
    assert.strictEqual(P.kindOf(t, n), "unsupported", t);
  }
});

test("sizes: fmt, utf8Len, limitFor, canMms, used and budget match the web app", () => {
  for (const n of [0, 1, 1023, 1024, 1536, 400000, 1048576, 1258291, 5 * 1048576, -5]) { assert.strictEqual(P.fmt(n), WA.fmt(n), String(n)); }
  for (const s of ["", "abc", "é", "日本", "😀x", "\ud83d"]) { assert.strictEqual(P.utf8Len(s), WA.utf8Len(s), s); }
  const dev = { id: "d1", default_sim: 2, caps: ["mms_send"], sims: [{ subscription_id: 1, label: "Work", mms_max_bytes: 600000 }, { subscription_id: 2, mms_max_bytes: null }] };
  const one = { id: "d2", sims: [{ subscription_id: 7, label: "Main", mms_max_bytes: 1048576 }] };
  for (const [d, sim] of [[dev, ""], [dev, "1"], [dev, "2"], [dev, "9"], [one, ""], [null, ""], [{}, undefined], [{ sims: [] }, null]]) {
    assert.deepStrictEqual(P.limitFor(d, sim), WA.limitFor(d, sim), JSON.stringify([d, sim]));
  }
  for (const d of [dev, one, null, { caps: [] }]) { assert.strictEqual(P.canMms(d), WA.canMms(d)); }
  const chips = [{ key: "a", size: 1000 }, { key: "b", origSize: 5000, size: 0 }, { key: "c", size: 7, state: "error" }];
  assert.strictEqual(P.used(chips, "hé", ""), WA.used(chips, "hé", ""));
  assert.strictEqual(P.budget(307200, chips, "text", "", "a"), WA.budget(307200, chips, "text", "", "a"));
  assert.strictEqual(P.budget(307200, [], "", ""), 307200 - 2048);
});

test("sizing: scaleDims, ladder, jpegName and plan match mmsfit.js", () => {
  for (const [w, h] of [[4000, 3000], [3000, 4000], [1600, 1200], [1700, 10], [640, 480], [500, 500], [1, 9000], [0, 0], [1281, 1281]]) {
    for (const l of [1600, 1280, 640, 320]) { assert.deepStrictEqual(P.scaleDims(w, h, l), WF.scaleDims(w, h, l)); }
    assert.deepStrictEqual(P.ladder(w, h), WF.ladder(w, h), w + "x" + h);
  }
  for (const n of ["IMG_1.HEIC", "photo.png", "a.b.webp", "noext", "", null, "x.toolongext"]) { assert.strictEqual(P.jpegName(n), WF.jpegName(n)); }
  const files = [file("a.jpg", "image/jpeg", 5e6), file("a.gif", "image/gif", 1000), file("a.gif", "image/gif", 400000), file("a.heic", "image/heic", 10),
    file("a.mp4", "video/mp4", 10), file("x", "", 10)];
  for (const f of files) {
    for (const b of [-1, 0, 999, 1000, 305152]) {
      const ours = P.plan(f, b), web = WF.plan(f, b);
      if (f.type === "video/mp4" && b > 0) { assert.deepStrictEqual(ours, { action: "refuse", code: "unsupported" }); continue; }   // pictures only
      if (f.type === "video/mp4") { assert.strictEqual(ours.action, "refuse"); continue; }
      assert.deepStrictEqual(ours, web, f.name + " " + b);
    }
  }
});

test("fit: the same attempts and the same result as the web app's fit", async () => {
  for (const [w, h, budget] of [[4000, 3000, 305152], [4000, 3000, 100000], [800, 600, 305152], [4000, 3000, 20000], [1600, 1200, 1e6]]) {
    const f = file("IMG_1.png", "image/png", 9e6, w, h), a = [], b = [];
    const ours = await P.fit(f, budget, fakeAdapter(a)).then(strip, (e) => ({ code: e.code, detail: e.detail }));
    const web = await WF.fit(f, budget, fakeAdapter(b)).then(strip, (e) => ({ code: e.code, detail: e.detail }));
    assert.deepStrictEqual(ours, web, w + "x" + h + " in " + budget);
    assert.deepStrictEqual(a, b);
  }
  // 4000x3000 in 300 KiB - overhead: 1600 at 0.85 is 1600*1200*0.85/4 = 408000 (too big), 0.6 = 288000 fits
  const r = await P.fit(file("IMG.png", "image/png", 9e6, 4000, 3000), 305152, fakeAdapter());
  assert.deepStrictEqual(strip(r), { type: "image/jpeg", name: "IMG.jpg", size: 288000, width: 1600, height: 1200 });
  const gif = file("a.gif", "image/gif", 1000);
  assert.strictEqual((await P.fit(gif, 5000, fakeAdapter())).blob, gif, "a GIF that fits goes as it is");
  await assert.rejects(P.fit(file("a.gif", "image/gif", 9000), 5000, fakeAdapter()), (e) => e.code === "gif_too_large" && e.detail === 5000);
  await assert.rejects(P.fit(file("a.heic", "image/heic", 9), 5000, fakeAdapter()), (e) => e.code === "heic");
  await assert.rejects(P.fit(file("a.jpg", "image/jpeg", 9), 5000, fakeAdapter()), (e) => e.code === "decode");
  await assert.rejects(P.fit(file("a.jpg", "image/jpeg", 9, 10, 10), 0, fakeAdapter()), (e) => e.code === "too_large");
});

test("checkAdd: pictures only, at most 10 in all, in order", () => {
  const ok = (n) => file("p" + n + ".jpg", "image/jpeg", 10);
  let r = P.checkAdd(0, [ok(1), file("v.mp4", "video/mp4", 1), file("h.heic", "", 1), ok(2)]);
  assert.deepStrictEqual(r.accepted.map((f) => f.name), ["p1.jpg", "p2.jpg"]);
  assert.deepStrictEqual(r.refused, [{ name: "v.mp4", code: "unsupported" }, { name: "h.heic", code: "heic" }]);
  r = P.checkAdd(8, [ok(1), ok(2), ok(3)]);
  assert.deepStrictEqual(r.accepted.map((f) => f.name), ["p1.jpg", "p2.jpg"]);
  assert.deepStrictEqual(r.refused, [{ name: "p3.jpg", code: "too_many" }]);
  assert.strictEqual(P.checkAdd(0, Array.from({ length: 12 }, (_, i) => ok(i))).accepted.length, 10);
  assert.deepStrictEqual(P.checkAdd(0, []), { accepted: [], refused: [] });
});

test("summary and sendBlock", () => {
  const lim = { bytes: 600000, known: true, simLabel: "Main" }, unknown = P.limitFor(null, "");
  assert.deepStrictEqual(P.summary([], "x", lim), { text: "", over: 0 });
  const two = [{ key: "a", state: "ready", size: 200000 }, { key: "b", state: "ready", size: 100000 }];
  assert.strictEqual(P.summary(two, "hi", lim).text, "2 pictures, 295 KB of 586 KB (Main carrier limit)");
  assert.strictEqual(P.summary([two[0]], "", unknown).text, "1 picture, 197 KB of 300 KB, carrier limit unknown");
  const big = [{ key: "a", state: "ready", size: 400000 }];
  assert.match(P.summary(big, "", unknown).text, /Over the limit by 93 KB$/);
  const dev = { caps: ["mms_send"] };
  assert.strictEqual(P.sendBlock([], "", lim, null), null);
  assert.strictEqual(P.sendBlock(two, "", lim, dev), null);
  assert.strictEqual(P.sendBlock(two, "", lim, null), null, "phones not known yet: the server decides");
  assert.strictEqual(P.sendBlock(two, "", lim, { caps: [] }), P.MSG_ENABLE);
  assert.match(P.MSG_ENABLE, /Settings/);
  assert.match(P.MSG_ENABLE, /MMS sending \(Beta\)/);
  assert.strictEqual(P.sendBlock([{ key: "a", state: "fitting", origSize: 9 }], "", lim, dev), "Wait until the pictures are ready.");
  assert.match(P.sendBlock(big, "", unknown, dev), /^Too large for MMS: over the limit by 93 KB \(300 KB maximum\)/);
  assert.match(P.sendBlock(Array.from({ length: 11 }, (_, i) => ({ key: "k" + i, state: "ready", size: 1 })), "", lim, dev), /at most 10/);
});

test("sendBody: text (may be empty) + attachments in order + the Advanced choices; never a subject", () => {
  assert.deepStrictEqual(P.sendBody("+61412345678", "", ["a", "b"], { device_id: "d1", sim: 2 }),
    { to: "+61412345678", text: "", device_id: "d1", sim: 2, attachments: ["a", "b"] });
  assert.deepStrictEqual(P.sendBody("+61412345678", "hi", [], {}), { to: "+61412345678", text: "hi" }, "no pictures: a plain SMS body");
  assert.deepStrictEqual(P.sendBody("+1", null, ["x"]), { to: "+1", text: "", attachments: ["x"] });
});

test("paste/drop helpers: files out of a DataTransfer, drag detection, the clipboard's picture type", () => {
  const f = file("a.png", "image/png", 3);
  assert.deepStrictEqual(P.filesOf({ files: [f], items: [] }), [f]);
  assert.deepStrictEqual(P.filesOf({ files: [], items: [{ kind: "string" }, { kind: "file", getAsFile: () => f }] }), [f]);
  assert.deepStrictEqual(P.filesOf({ files: [], items: [{ kind: "string", getAsFile: () => f }] }), [], "text only: a normal paste");
  assert.deepStrictEqual(P.filesOf(null), []);
  assert.strictEqual(P.hasFiles({ types: ["Files"] }), true);
  assert.strictEqual(P.hasFiles({ types: ["text/plain"], items: [{ kind: "file" }] }), true);
  assert.strictEqual(P.hasFiles({ types: ["text/plain", "text/uri-list"], items: [{ kind: "string" }] }), false);
  assert.strictEqual(P.hasFiles(null), false);
  assert.strictEqual(P.clipboardType(["text/html", "image/png"]), "image/png");
  assert.strictEqual(P.clipboardType(["image/svg+xml", "image/jpeg"]), "image/jpeg");
  assert.strictEqual(P.clipboardType(["image/bmp"]), "image/bmp", "an odd picture type is passed on (then refused by checkAdd)");
  assert.strictEqual(P.clipboardType(["text/plain"]), "");
  assert.strictEqual(P.pastedName("image/png", 1), "pasted-picture.png");
  assert.strictEqual(P.pastedName("image/jpeg", 2), "pasted-picture-2.jpg");
});

test("errorText: short sentences for the fitting, upload and send refusals; null for the rest", () => {
  assert.strictEqual(P.errorText("device_lacks_mms"), P.MSG_ENABLE);
  assert.strictEqual(P.errorText("mms_disabled"), "Picture messages are switched off on this server.");
  assert.strictEqual(P.errorText("mms_too_large", "307200"), "Too large for MMS (max 300 KB). Remove a picture or send fewer.");
  assert.strictEqual(P.errorText("payload_too_large", "max 2097152 bytes"), "Too large for MMS. Remove a picture or send fewer.");
  assert.strictEqual(P.errorText("too_large", 5000), "Too large for MMS (max 5 KB). Remove a picture or send fewer.");
  assert.match(P.errorText("gif_too_large", 5000), /GIF is too large for MMS \(max 5 KB\)/);
  assert.strictEqual(P.errorText("too_many_attachments"), "Too many pictures: an MMS takes at most 10.");
  assert.strictEqual(P.errorText("too_many"), P.errorText("too_many_attachments"));
  for (const c of ["unsupported", "unsupported_type", "type_mismatch"]) { assert.strictEqual(P.errorText(c), "Only JPEG, PNG, GIF and WebP pictures can be sent."); }
  assert.match(P.errorText("heic"), /HEIC/);
  assert.match(P.errorText("rate_limited"), /wait a minute/i);
  assert.match(P.errorText("unknown_attachment"), /Send again/);
  assert.strictEqual(P.errorText("bad_number"), null);
  assert.strictEqual(P.errorText(undefined), null);
  assert.match(P.clipboardError({ name: "NotAllowedError" }), /did not allow.*Ctrl\+V/);
  assert.match(P.clipboardError({ name: "unsupported" }), /cannot read pictures.*Ctrl\+V/);
  assert.match(P.clipboardError(new Error("x")), /Ctrl\+V/);
});
