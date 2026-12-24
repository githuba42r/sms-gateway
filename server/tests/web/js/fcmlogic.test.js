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

const OPTS = { projectId: "example-project-0000", applicationId: "1:000000000000:android:0000", apiKey: "FIXTURE-DUMMY-API-KEY", gcmSenderId: "000000000000" };

// ---- Task 27: view + Reset with confirm ----
test("service account Reset: shown for a stored key, disabled with an explanation for a file-sourced one", () => {
  let v = L.viewModel({ configured: false, source: null, client_options: OPTS });
  assert.strictEqual(v.showReset, false);                       // client options have their own Reset
  v = L.viewModel({ configured: true, source: "db", project_id: "p", client_options: null });
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, false);
  assert.strictEqual(v.showUpload, false);                       // no paste box / upload once stored
  v = L.viewModel({ configured: true, source: "file", project_id: "p", client_options: OPTS });
  assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, true);
  assert.match(v.resetNote, /FCM_SERVICE_ACCOUNT/); assert.match(v.resetNote, /edit the file/);
});

test("client options are read-only once all four are saved; loader and inputs hidden; apiKey shown in full", () => {
  let v = L.viewModel({ configured: false, source: null, client_options: OPTS });
  assert.strictEqual(v.options.complete, true);
  assert.deepStrictEqual([v.options.showEdit, v.options.showView, v.options.showReset], [false, true, true]);
  assert.deepStrictEqual(v.options.rows.map((r) => r.label), ["projectId", "applicationId", "gcmSenderId", "apiKey"]);
  assert.strictEqual(v.options.rows[3].value, OPTS.apiKey);
});

test("fewer than four client options keep the loader and the inputs", () => {
  [null, {}, { projectId: "example-project-0000" }, Object.assign({}, OPTS, { apiKey: "" }), Object.assign({}, OPTS, { gcmSenderId: "  " })].forEach((co) => {
    const v = L.viewModel({ configured: false, source: null, client_options: co });
    assert.strictEqual(v.options.complete, false, JSON.stringify(co));
    assert.deepStrictEqual([v.options.showEdit, v.options.showView, v.options.showReset], [true, false, false]);
  });
});

test("Step 1 fields are refilled only after load, a save, or a client-options reset", () => {
  ["load", "optionsSaved", "optionsReset"].forEach((r) => assert.strictEqual(L.shouldFillOptions(r), true, r));
  ["keyValidated", "keyReset", "reinit", "statusRefresh", undefined].forEach((r) => assert.strictEqual(L.shouldFillOptions(r), false, String(r)));
});

test("reset requests are per file and carry the confirmation", () => {
  assert.deepStrictEqual(L.resetRequest("sa"), { method: "DELETE", path: "/api/v1/admin/fcm", body: { confirm: "reset" } });
  assert.deepStrictEqual(L.resetRequest("opts"), { method: "DELETE", path: "/api/v1/admin/fcm/client-options", body: { confirm: "reset" } });
  assert.strictEqual(L.resetRequest("both"), null);
  assert.match(L.resetDoneText("sa", false), /key removed/);
  assert.match(L.resetDoneText("sa", true), /FCM_SERVICE_ACCOUNT file/);
  assert.match(L.resetDoneText("opts"), /client options removed/i);
});

test("reset copy states exactly what is deleted and the consequence, per file", () => {
  const sa = L.resetCopy("sa"), op = L.resetCopy("opts");
  assert.match(sa.deletes.join(" "), /service-account key/i);
  assert.doesNotMatch(sa.deletes.join(" "), /projectId|apiKey/);
  assert.match(op.deletes.join(" "), /projectId/); assert.match(op.deletes.join(" "), /apiKey/);
  [sa, op].forEach((c) => {
    assert.match(c.consequence, /Sending messages will return 503 and phones can't be woken until you set this up again/);
    assert.match(c.confirmLabel, /^Yes, reset /); assert.ok(c.title && c.ack === "I understand");
  });
  assert.match(sa.confirmLabel, /service-account key/i); assert.match(op.confirmLabel, /client options/i);
  assert.strictEqual(L.resetCopy("nope"), null);
});

test("confirm panel: opens closed-to-confirm, confirm needs the tick, Cancel and Escape abort", () => {
  let s = L.confirmInitial();
  assert.deepStrictEqual([s.open, s.ticked, L.canConfirm(s)], [false, false, false]);
  // confirm while closed does nothing
  assert.strictEqual(L.confirmStep(s, { type: "confirm" }).fire, false);
  s = L.confirmStep(s, { type: "open" });
  assert.deepStrictEqual([s.open, s.ticked, L.canConfirm(s)], [true, false, false]);
  // confirm without the tick: still open, nothing fires
  let r = L.confirmStep(s, { type: "confirm" });
  assert.strictEqual(r.fire, false); assert.strictEqual(r.open, true);
  s = L.confirmStep(s, { type: "tick", value: true });
  assert.strictEqual(L.canConfirm(s), true);
  s = L.confirmStep(s, { type: "tick", value: false });
  assert.strictEqual(L.canConfirm(s), false);
  s = L.confirmStep(s, { type: "tick", value: true });
  r = L.confirmStep(s, { type: "confirm" });
  assert.strictEqual(r.fire, true); assert.strictEqual(r.open, false); assert.strictEqual(r.ticked, false);
});

test("Cancel and Escape really abort and forget the tick", () => {
  ["cancel", "escape"].forEach((type) => {
    let s = L.confirmStep(L.confirmStep(L.confirmInitial(), { type: "open" }), { type: "tick", value: true });
    s = L.confirmStep(s, { type: type });
    assert.deepStrictEqual([s.open, s.ticked, s.fire], [false, false, false], type);
    // reopening starts unticked: a stale tick can never arm the button
    s = L.confirmStep(s, { type: "open" });
    assert.deepStrictEqual([s.open, s.ticked, L.canConfirm(s)], [true, false, false], type);
    assert.strictEqual(L.confirmStep(s, { type: "confirm" }).fire, false);
  });
});

test("ticking while the panel is closed is ignored", () => {
  const s = L.confirmStep(L.confirmInitial(), { type: "tick", value: true });
  assert.deepStrictEqual([s.open, s.ticked], [false, false]);
});

// ---- Task 29: a stored key that cannot be used is still stored (no dead end) ----
const BROKEN = { configured: false, source: "db", stored: true, stored_unusable: true, project_id: null, stored_ts: 1700000000,
  stored_error: "the stored service account could not be decrypted or parsed: press Reset service-account key on this page first, then add the key again",
  client_options: null };

test("stored but unusable: no upload box, Reset and Re-initialise offered, the error is shown", () => {
  const v = L.viewModel(BROKEN, (ts) => "T" + ts);
  assert.strictEqual(v.configured, false);
  assert.strictEqual(v.unusable, true);
  assert.strictEqual(v.showUpload, false);
  assert.deepStrictEqual([v.showReset, v.resetDisabled, v.showReinit], [true, false, true]);
  assert.match(v.summary, /stored/); assert.match(v.summary, /cannot be used/); assert.match(v.summary, /T1700000000/);
  assert.strictEqual(v.error, BROKEN.stored_error);
  assert.strictEqual(v.showHowTo, false);
});

test("file configured but unusable: no upload box, Reset disabled with the file explanation, error shown", () => {
  const v = L.viewModel({ configured: false, source: "file", stored: false, stored_unusable: false, stored_error: "cannot read service account file: No such file or directory", client_options: null });
  assert.strictEqual(v.showUpload, false); assert.strictEqual(v.showReset, true); assert.strictEqual(v.resetDisabled, true);
  assert.match(v.resetNote, /FCM_SERVICE_ACCOUNT/); assert.match(v.error, /No such file/);
});

test("nothing stored: upload box, how-to, no error", () => {
  const v = L.viewModel({ configured: false, source: null, stored: false, stored_unusable: false, stored_error: null });
  assert.deepStrictEqual([v.showUpload, v.showHowTo, v.unusable, v.error], [true, true, false, ""]);
});

test("reset done text for a stored-unusable key is the plain 'removed' text", () => {
  assert.match(L.resetDoneText("sa", false), /Service-account key removed/);
});
