const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const L = require(path.join(__dirname, "../../../smsgw/web/static/fcmlogic.js"));

test("unconfigured view offers paste + upload, no reset/reinit", () => {
  const v = L.viewModel({ configured: false, source: null, project_id: null, stored_ts: null });
  assert.deepStrictEqual([v.configured, v.showUpload, v.showReset, v.showReinit], [false, true, false, false]);
});

test("db-configured view is read only with a masked summary and both buttons", () => {
  const v = L.viewModel({ configured: true, source: "db", project_id: "proj-1", stored_ts: 1700000000 },
    (ts) => "T" + ts);
  assert.strictEqual(v.showUpload, false);
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, false);
  assert.strictEqual(v.showReinit, true);
  assert.strictEqual(v.summary, "Service account stored (encrypted) — project proj-1, stored T1700000000");
  assert.ok(!/private|BEGIN|@/.test(v.summary));
});

test("file-configured view disables reset with an explanation", () => {
  const v = L.viewModel({ configured: true, source: "file", project_id: "p", stored_ts: null });
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, true);
  assert.match(v.resetNote, /FCM_SERVICE_ACCOUNT/);
  assert.strictEqual(v.showReinit, true);
  assert.match(v.summary, /file/);
});

test("state machine: idle -> validating -> ok", () => {
  let s = L.initial();
  assert.strictEqual(s.phase, "idle");
  s = L.step(s, { type: "start", what: "Validating with Google" });
  assert.strictEqual(s.phase, "validating"); assert.strictEqual(s.busy, true);
  assert.match(L.statusText(s), /Validating with Google/);
  s = L.step(s, { type: "success", message: "done" });
  assert.strictEqual(s.phase, "ok"); assert.strictEqual(s.busy, false);
  assert.strictEqual(L.statusText(s), "✓ done");
});

test("state machine: error and timeout; start while busy is ignored", () => {
  let s = L.step(L.initial(), { type: "start" });
  assert.strictEqual(L.step(s, { type: "start" }), s);
  const e = L.step(s, { type: "failure", message: "invalid_service_account: bad" });
  assert.strictEqual(e.phase, "error"); assert.strictEqual(L.statusText(e), "invalid_service_account: bad");
  const t = L.step(s, { type: "timeout" });
  assert.strictEqual(t.phase, "error"); assert.match(L.statusText(t), /timed out.*network access to Google/i);
  assert.strictEqual(L.step(e, { type: "start" }).phase, "validating");
});

test("successMessage names the project and storage", () => {
  assert.strictEqual(L.successMessage("p1", true), "Validated: token obtained for project p1 (stored encrypted)");
  assert.strictEqual(L.successMessage("p1", false), "Validated: token obtained for project p1");
});

test("withTimeout resolves to the result or to a timeout marker", async () => {
  const fired = [];
  const timers = { set: (fn, ms) => { fired.push(ms); return 1; }, clear: () => {} };
  const ok = await L.withTimeout(Promise.resolve({ ok: true }), 30000, timers);
  assert.deepStrictEqual(ok, { ok: true }); assert.deepStrictEqual(fired, [30000]);
  const timers2 = { set: (fn) => { fn(); return 2; }, clear: () => {} };
  const t = await L.withTimeout(new Promise(() => {}), 5, timers2);
  assert.deepStrictEqual(t, { timedOut: true });
});

// ---- Task 26 ----
test("Step 1 fields are only filled on first load, after a save, after a clearing reset and after Load", () => {
  ["load", "optionsSaved", "resetCleared"].forEach((r) => assert.strictEqual(L.shouldFillOptions(r), true, r));
  ["keyValidated", "reinit", "resetKept", "statusRefresh", undefined].forEach((r) => assert.strictEqual(L.shouldFillOptions(r), false, String(r)));
});

test("reset view: card shown when a key or client options are stored; disabled only for a file with nothing else", () => {
  const opts = { projectId: "p-12345", applicationId: "a", apiKey: "k", gcmSenderId: "1" };
  let v = L.viewModel({ configured: false, source: null, client_options: opts });
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, false);
  v = L.viewModel({ configured: true, source: "db", project_id: "p", client_options: null });
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, false);
  v = L.viewModel({ configured: true, source: "file", project_id: "p", client_options: opts });
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, false);
  v = L.viewModel({ configured: true, source: "file", project_id: "p", client_options: null });
  assert.strictEqual(v.resetDisabled, true);
  v = L.viewModel({ configured: false, source: null, client_options: null });
  assert.strictEqual(v.showReset, false);
});

test("reset choice maps to the request: keep (default) or also clear client options", () => {
  assert.strictEqual(L.RESET_DEFAULT, "keep");
  assert.strictEqual(L.resetPath("keep"), "/api/v1/admin/fcm?keep_client_options=1");
  assert.strictEqual(L.resetPath("clear"), "/api/v1/admin/fcm");
  assert.strictEqual(L.resetPath("anything else"), "/api/v1/admin/fcm?keep_client_options=1");   // safe default
  assert.match(L.resetDoneText("keep", false), /client options kept/);
  assert.match(L.resetDoneText("clear", false), /client options cleared/);
  assert.match(L.resetDoneText("keep", true), /FCM_SERVICE_ACCOUNT file/);
});
