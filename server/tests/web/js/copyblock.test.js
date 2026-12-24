const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const C = require(path.join(__dirname, "../../../smsgw/web/static/copyblock.js"));

const CONF = "server_name sms.example.com;   # CHANGE\nadd_header X \"a b\" always;\n\tindent\n";

test("textOf returns the block text exactly, placeholders preserved", () => {
  assert.strictEqual(C.textOf({ textContent: CONF }), CONF);
  assert.ok(C.textOf({ textContent: CONF }).includes("sms.example.com"));
  assert.strictEqual(C.textOf(null), "");
  assert.strictEqual(C.textOf({}), "");
});

test("messages", () => {
  assert.strictEqual(C.doneMessage("nginx config"), "Copied nginx config");
  assert.match(C.MANUAL_MESSAGE, /Press Ctrl\+C \/ Cmd\+C to copy/);
  assert.ok(C.CLEAR_MS >= 2000 && C.CLEAR_MS <= 10000);
});

test("clipboard API success copies exactly the text", async () => {
  let got = null, selected = 0;
  const r = await C.copy(CONF, "nginx config", { clipboard: { writeText: async (t) => { got = t; } }, select: () => { selected++; }, execCopy: () => { throw new Error("not used"); } });
  assert.deepStrictEqual(r, { ok: true, how: "clipboard", message: "Copied nginx config" });
  assert.strictEqual(got, CONF);
});

test("clipboard rejects: select + execCommand fallback", async () => {
  let selected = 0;
  const r = await C.copy(CONF, "Caddyfile", { clipboard: { writeText: () => Promise.reject(new Error("denied")) }, select: () => { selected++; }, execCopy: () => true });
  assert.deepStrictEqual(r, { ok: true, how: "execCommand", message: "Copied Caddyfile" });
  assert.strictEqual(selected, 1);
});

test("clipboard absent: execCommand fallback; execCommand throws or false: manual hint with text selected", async () => {
  let selected = 0;
  const sel = () => { selected++; };
  assert.strictEqual((await C.copy(CONF, "x", { clipboard: undefined, select: sel, execCopy: () => true })).how, "execCommand");
  const r = await C.copy(CONF, "x", { clipboard: undefined, select: sel, execCopy: () => false });
  assert.deepStrictEqual(r, { ok: false, how: "manual", message: C.MANUAL_MESSAGE });
  const r2 = await C.copy(CONF, "x", { select: sel, execCopy: () => { throw new Error("blocked"); } });
  assert.deepStrictEqual(r2, { ok: false, how: "manual", message: C.MANUAL_MESSAGE });
  const r3 = await C.copy(CONF, "x", {});
  assert.strictEqual(r3.how, "manual");
  assert.ok(selected >= 3);
});

test("clipboard that throws synchronously is handled", async () => {
  const r = await C.copy(CONF, "x", { clipboard: { writeText: () => { throw new Error("no"); } }, select() {}, execCopy: () => false });
  assert.strictEqual(r.how, "manual");
});
