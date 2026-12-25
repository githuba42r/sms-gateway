const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const A = require(path.join(__dirname, "../../../smsgw/web/static/attachmodel.js"));

const dev = (o) => Object.assign({ id: "d1", default_sim: 1, caps: ["mms_recv", "mms_send"],
  sims: [{ subscription_id: 1, label: "SIM 1", mms_max_bytes: 1024 * 1024 }, { subscription_id: 2, label: "Work", mms_max_bytes: null }] }, o);
const ready = (size, id) => ({ key: "k" + id, state: "ready", size: size, origSize: size, id: "a" + id });

test("types are normalised and classified like the server's allow-list", () => {
  assert.strictEqual(A.normType("IMAGE/JPG; x=1"), "image/jpeg");
  assert.strictEqual(A.normType("", "Card.VCF"), "text/vcard");
  assert.strictEqual(A.normType("application/octet-stream", "a.m4a"), "audio/mp4");
  assert.deepStrictEqual(["image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "video/mp4", "text/x-vcard", "application/pdf", "image/svg+xml"]
    .map((t) => A.kindOf(t)), ["image", "image", "image", "gif", "heic", "asis", "asis", "unsupported", "unsupported"]);
  assert.strictEqual(A.kindOf("", "IMG_0001.HEIC"), "heic");
});

test("bytes are shown 1024-based", () => {
  assert.deepStrictEqual([A.fmt(500), A.fmt(412 * 1024), A.fmt(1024 * 1024), A.fmt(1.25 * 1024 * 1024), A.fmt(300 * 1024)],
    ["500 B", "412 KB", "1 MB", "1.3 MB", "300 KB"]);
  assert.strictEqual(A.utf8Len("aé😀"), 1 + 2 + 4);
});

test("the limit comes from the chosen SIM, else the fallback", () => {
  assert.deepStrictEqual(A.limitFor(dev(), ""), { bytes: 1048576, known: true, simLabel: "SIM 1" });
  assert.deepStrictEqual(A.limitFor(dev(), "2"), { bytes: 300 * 1024, known: false, simLabel: "Work" });
  assert.strictEqual(A.limitFor(null, "").bytes, A.FALLBACK_LIMIT);
});

test("budget = limit - text - 2 KiB - the other files", () => {
  const chips = [ready(1000, 1), ready(500, 2), { key: "bad", state: "error", size: 9999 }];
  assert.strictEqual(A.used(chips, "héllo", "S"), 1000 + 500 + 6 + 1 + 2048);
  assert.strictEqual(A.budget(10000, chips, "", "", "k1"), 10000 - 500 - 2048);
});

test("meter and announcement wording", () => {
  const lim = { bytes: 1024 * 1024, known: true, simLabel: "SIM 1" };
  const m = A.meter([ready(410 * 1024, 1)], "", "", lim);
  assert.strictEqual(m.text, "412 KB of 1 MB (SIM 1 carrier limit)");
  assert.strictEqual(A.meter([], "", "", { bytes: 300 * 1024, known: false }).text, "2 KB of 300 KB, carrier limit unknown");
  const over = [ready(700 * 1024, 1), ready(500 * 1024, 2), { key: "x", state: "ready", size: 2 * 1024 }];
  const a = A.announcement(over, "", "", lim);
  assert.match(a, /^3 files attached, 1\.2 MB, over the limit by 180 KB$/);
  assert.strictEqual(A.announcement([], "", "", lim), "No files attached");
});

test("chip state machine", () => {
  let chips = [];
  const c = A.newChip({ name: "p.png", type: "image/png", size: 5000 });
  assert.strictEqual(c.state, "fitting");
  chips = A.reduce(chips, { type: "add", chip: c });
  chips = A.reduce(chips, { type: "fitted", key: c.key, size: 1200, mime: "image/jpeg", name: "p.jpg", preview: "data:x" });
  assert.deepStrictEqual([chips[0].state, chips[0].size, chips[0].type, chips[0].name], ["uploading", 1200, "image/jpeg", "p.jpg"]);
  chips = A.reduce(chips, { type: "progress", key: c.key, value: 1.7 });
  assert.strictEqual(chips[0].progress, 1);
  chips = A.reduce(chips, { type: "failed", key: c.key, code: "network" });
  assert.ok(A.retryable(chips[0].error));
  chips = A.reduce(chips, { type: "retry", key: c.key });
  assert.strictEqual(chips[0].state, "fitting");
  chips = A.reduce(chips, { type: "fitted", key: c.key, size: 1200 });
  assert.strictEqual(chips[0].type, "image/jpeg");                      // kept when not given again
  chips = A.reduce(chips, { type: "uploaded", key: c.key, id: "att1" });
  assert.deepStrictEqual(A.readyIds(chips), ["att1"]);
  assert.strictEqual(A.reduce(chips, { type: "remove", key: c.key }).length, 0);
  assert.notStrictEqual(A.reduce(chips, { type: "progress", key: c.key, value: 0.5 }), chips);   // never mutates
});

test("send state", () => {
  const lim = { bytes: 10000, known: true, simLabel: "SIM 1" };
  assert.deepStrictEqual(A.sendState([], "hi", "", lim, dev()), { ok: true, mms: false, reason: "" });
  assert.strictEqual(A.sendState([], " ", "", lim, dev()).ok, false);
  assert.strictEqual(A.sendState([ready(100, 1)], "", "", lim, dev()).ok, true);
  assert.match(A.sendState([ready(100, 1)], "", "", lim, dev({ caps: ["mms_recv"] })).reason, /MMS sending \(Beta\)/);
  assert.match(A.sendState([ready(9000, 1)], "", "", lim, dev()).reason, /^Too large for MMS: over the limit by 1 KB \(10 KB maximum\)\.$/);
  assert.match(A.sendState([{ key: "u", state: "uploading", size: 1 }], "", "", lim, dev()).reason, /Wait/);
  assert.match(A.sendState([{ key: "e", state: "error", error: { code: "network" } }], "", "", lim, dev()).reason, /retry/);
  const many = Array.from({ length: 11 }, (_, i) => ready(1, i));
  assert.match(A.sendState(many, "", "", { bytes: 1e9, known: true }, dev()).reason, /at most 10/);
  assert.strictEqual(A.sendLabel([ready(1, 1)]), "Send MMS");
  assert.strictEqual(A.sendLabel([]), "Send message");
});

test("error and reason wording", () => {
  assert.strictEqual(A.errorText({ code: "gif_too_large", detail: 307200 }), "GIF too large for MMS (max 300 KB)");
  assert.strictEqual(A.errorText({ code: "too_large", detail: 1048576 }), "Too large for MMS (max 1 MB)");
  assert.match(A.errorText({ code: "heic" }), /convert to JPEG/);
  assert.strictEqual(A.errorText({ code: "quota_exceeded" }), "Attachment storage is full");
  assert.match(A.sendErrorText("mms_too_large", "307200"), /max 300 KB/);
  assert.strictEqual(A.sendErrorText("empty_text"), null);
  assert.strictEqual(A.reasonText("mms_error_data_disabled"), "Mobile data is off on the phone: MMS needs mobile data");
  assert.strictEqual(A.reasonText("mms_rejected_132"), "The carrier rejected the MMS (status 132)");
  // every MMS reason the phone reports has a sentence (the phone may send other codes: those fall back to the code's words)
  const C = JSON.parse(require("fs").readFileSync(require("path").join(__dirname, "../../../../docs/test-vectors-mms.json"), "utf8")).contract;
  for (const r of C.report.failed_reasons.filter((x) => /^(mms_|attachment_|interrupted_|encode_|too_many_|invalid_job)/.test(x) && x !== "mms_error_77")) {
    assert.ok(A.reasonText(r), r);
  }
  assert.strictEqual(A.reasonText("no_service"), "");
});

test("display of received/sent attachments", () => {
  const img = { id: "a/1", content_type: "image/jpeg", size: 245760, name: "IMG.jpg", state: "ready", has_thumb: true };
  assert.deepStrictEqual(A.display(img, "Ann"), { kind: "image", src: "/api/v1/attachments/a%2F1", thumb: "/api/v1/attachments/a%2F1?thumb=1",
    alt: "Image from Ann, 240 KB", label: "IMG.jpg" });
  assert.strictEqual(A.display(Object.assign({}, img, { name: null, has_thumb: false }), "").thumb, "/api/v1/attachments/a%2F1");
  assert.strictEqual(A.sender({ direction: "in", address: "+61412345678" }), "+********678");
  assert.strictEqual(A.sender({ direction: "in", address: "+61412345678" }, () => "Ann Lee"), "Ann Lee");
  assert.strictEqual(A.sender({ direction: "in", address: "ACME" }), "ACME");
  assert.strictEqual(A.sender({ direction: "out", address: "+61412345678" }), "you");
  assert.strictEqual(A.display({ state: "pending" }).label, "Arriving from phone…");
  assert.strictEqual(A.display({ state: "missing" }).label, "Not available (removed on the phone)");
  assert.strictEqual(A.display({ id: "v", content_type: "video/mp4", size: 2048, state: "ready" }).kind, "video");
  assert.strictEqual(A.display({ id: "c", content_type: "text/vcard", size: 90, name: "ann.vcf", state: "ready" }).label, "Contact card: ann.vcf");
  assert.strictEqual(A.display({ id: "f", content_type: "application/octet-stream", size: 9, state: "ready" }).kind, "file");
  const g = A.gallery([{ attachments: [img, { id: "b", content_type: "video/mp4", state: "ready" }] }, { attachments: [{ id: "c", content_type: "image/png", state: "pending" }] }, {}]);
  assert.deepStrictEqual(g.map((x) => x.id), ["a/1"]);
  assert.strictEqual(A.groupLine({ participants: ["+61433333333", "+61444444444"] }, (n) => (n === "+61433333333" ? "Bob" : "")),
    "Group · 3 people: Bob, +61444444444");
  assert.strictEqual(A.groupLine({}), "");
});

test("drag kinds: files, a page link/image, and plain text (Task 65)", () => {
  assert.strictEqual(A.dragKind({ types: ["Files"] }), "files");
  assert.strictEqual(A.dragKind({ types: [], items: [{ kind: "file" }] }), "files");
  assert.strictEqual(A.dragKind({ types: ["text/uri-list", "text/html"] }), "link");
  assert.strictEqual(A.dragKind({ types: ["text/plain"] }), "other");
  assert.strictEqual(A.dragKind(null), "other");
  assert.strictEqual(A.dragKind({ types: ["text/plain"], items: [{ kind: "string" }] }), "other");
});

test("drop kinds: a file wins; a page image without a file is refused with the hint; text stays native (Task 65)", () => {
  assert.strictEqual(A.dropKind({ types: ["Files", "text/uri-list"], files: 1 }), "files");
  assert.strictEqual(A.dropKind({ types: ["text/uri-list", "text/html"], files: 0, html: '<img src="https://x.test/a">', uri: "https://x.test/a" }), "webimage");
  assert.strictEqual(A.dropKind({ types: ["text/uri-list"], files: 0, html: "", uri: "https://x.test/pic.JPG?w=1" }), "webimage");
  assert.strictEqual(A.dropKind({ types: ["text/uri-list", "text/plain"], files: 0, html: "", uri: "https://x.test/page" }), "other");
  assert.strictEqual(A.dropKind({ types: ["text/plain"], files: 0, html: "", uri: "" }), "other");
  assert.strictEqual(A.dropKind({ types: ["text/html"], files: 0, html: "<b>selected</b> text", uri: "" }), "other");
  assert.strictEqual(A.DROP_HINT, "Drop an image file, or use Attach");
});
