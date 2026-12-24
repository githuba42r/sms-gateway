const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const S = require(path.join(__dirname, "../../../smsgw/web/static/fcmsteps.js"));

const GENERIC = {
  firebase: "https://console.firebase.google.com/project/_/settings/serviceaccounts/adminsdk",
  cloud: "https://console.cloud.google.com/iam-admin/serviceaccounts",
  fcmApi: "https://console.cloud.google.com/apis/library/fcm.googleapis.com",
};

test("valid project id builds the three deep links", () => {
  const l = S.deepLinks("example-project-0000");
  assert.strictEqual(l.specific, true);
  assert.strictEqual(l.firebase, "https://console.firebase.google.com/project/example-project-0000/settings/serviceaccounts/adminsdk");
  assert.strictEqual(l.cloud, "https://console.cloud.google.com/iam-admin/serviceaccounts?project=example-project-0000");
  assert.strictEqual(l.fcmApi, "https://console.cloud.google.com/apis/library/fcm.googleapis.com?project=example-project-0000");
});

test("invalid or hostile project ids fall back to the generic links", () => {
  const bad = ["", null, undefined, 42, "ab", "Upper-Case-1", "1starts-digit", "ends-with-dash-", "a;b-c-d-e-f", "proj/../x-yyyy",
    "proj id-xxxx", "proj?x=1-aaaa", "a".repeat(31), "proj\n-aaaa", "proj-aaaa#frag", "pröj-aaaa"];
  bad.forEach((id) => {
    const l = S.deepLinks(id);
    assert.strictEqual(l.specific, false, String(id));
    assert.strictEqual(l.firebase, GENERIC.firebase);
    assert.strictEqual(l.cloud, GENERIC.cloud);
    assert.strictEqual(l.fcmApi, GENERIC.fcmApi);
  });
});

test("accepted ids never put ; / space ? # into an href", () => {
  ["abcdef", "a" + "b".repeat(28) + "c", "my-proj-123"].forEach((id) => {
    const l = S.deepLinks(id);
    assert.strictEqual(l.specific, true);
    [l.firebase, l.cloud, l.fcmApi].forEach((u) => assert.ok(!/[;\s#]/.test(u) && (u.match(/\?/g) || []).length <= 1, u));
  });
  assert.strictEqual(S.deepLinks("a" + "b".repeat(29) + "c").specific, false);   // 31 chars
});

const OPTS = { projectId: "p-12345", applicationId: "1:2:android:3", apiKey: "k", gcmSenderId: "2" };

test("unconfigured: both steps pending", () => {
  const v = S.stepsView({ configured: false, source: null, project_id: null, client_options: null }, {});
  assert.strictEqual(v.step1.done, false);
  assert.match(v.step1.text, /Not done yet/);
  assert.strictEqual(v.step2.done, false);
  assert.match(v.step2.text, /Not done yet/);
  assert.strictEqual(v.allDone, false);
  assert.strictEqual(v.projectId, null);
  assert.strictEqual(v.overall, "Not configured yet. Complete step 1 and step 2.");
});

test("client options saved: step 1 done with project id, step 2 pending, links use the project", () => {
  const v = S.stepsView({ configured: false, source: null, project_id: null, client_options: OPTS }, {});
  assert.strictEqual(v.step1.done, true);
  assert.strictEqual(v.step1.text, "✓ Client options saved — project p-12345");
  assert.strictEqual(v.step2.done, false);
  assert.strictEqual(v.projectId, "p-12345");
  assert.strictEqual(v.links.specific, true);
});

test("validated this session: wording from the brief", () => {
  const v = S.stepsView({ configured: true, source: "db", project_id: "p-12345", client_options: OPTS }, { validatedNow: true });
  assert.strictEqual(v.step2.done, true);
  assert.strictEqual(v.step2.text, "✓ Validated — Google accepted the key — project p-12345");
  assert.strictEqual(v.allDone, true);
  assert.match(v.overall, /Configured: yes/);
  assert.match(v.overall, /Re-initialise/);
  assert.match(v.overall, /pairing a phone .* later/i);
});

test("read-only configured (after reload) and file-sourced", () => {
  const db = S.stepsView({ configured: true, source: "db", project_id: "p-12345", client_options: OPTS }, {});
  assert.strictEqual(db.step2.text, "✓ Key stored and validated — project p-12345. Use Re-initialise to re-check it.");
  const file = S.stepsView({ configured: true, source: "file", project_id: "p-12345", client_options: null }, {});
  assert.strictEqual(file.step2.done, true);
  assert.match(file.step2.text, /FCM_SERVICE_ACCOUNT file/);
  assert.strictEqual(file.step1.done, false);
  assert.strictEqual(file.projectId, "p-12345");
  assert.strictEqual(file.allDone, false);
});

test("hostile project id in status is not turned into a specific link", () => {
  const v = S.stepsView({ configured: false, client_options: Object.assign({}, OPTS, { projectId: "x;y/z w" }) }, {});
  assert.strictEqual(v.links.specific, false);
});

// ---- Task 26 ----
const SAOK = { configured: true, source: "db", project_id: "p-12345", client_options: OPTS };

test("a failed last check turns the Step 2 line red and not-done", () => {
  const v = S.stepsView({ ...SAOK, last_check: { ok: false, ts: 1700000000, error: "Google rejected the key" } }, { fmt: (t) => "T" + t });
  assert.strictEqual(v.step2.done, false);
  assert.strictEqual(v.step2.failed, true);
  assert.match(v.step2.text, /^✗ /);
  assert.match(v.step2.text, /Google rejected the key/);
  assert.match(v.step2.text, /T1700000000/);
  assert.match(v.step2.text, /Re-initialise/);
  assert.strictEqual(v.allDone, false);
  assert.doesNotMatch(v.step2.text, /Key stored and validated/);
  assert.doesNotMatch(v.overall, /^Configured: yes\. Press Re-initialise to confirm.*complete/);
});

test("an ok or missing last check keeps the green line", () => {
  assert.match(S.stepsView({ ...SAOK, last_check: { ok: true, ts: 1 } }, {}).step2.text, /Key stored and validated/);
  assert.match(S.stepsView({ ...SAOK, last_check: null }, {}).step2.text, /Key stored and validated/);
  assert.strictEqual(S.stepsView({ ...SAOK, last_check: null }, {}).step2.failed, false);
});

test("project mismatch between client options and service account gives an inline, non-blocking warning", () => {
  const v = S.stepsView({ ...SAOK, project_id: "other-proj-9", service_account_project_id: "other-proj-9" }, {});
  assert.match(v.warning, /p-12345/); assert.match(v.warning, /other-proj-9/);
  assert.strictEqual(v.allDone, true);
  assert.strictEqual(S.stepsView(SAOK, {}).warning, "");
  assert.strictEqual(S.stepsView({ configured: false, client_options: OPTS }, {}).warning, "");
});

test("deep links fall back to whichever project id is valid", () => {
  const bad = { ...OPTS, projectId: "A;b" };
  let v = S.stepsView({ ...SAOK, client_options: bad }, {});
  assert.strictEqual(v.projectId, "p-12345"); assert.strictEqual(v.links.specific, true);   // service account project
  v = S.stepsView({ configured: true, source: "db", project_id: "BAD ID", client_options: OPTS }, {});
  assert.strictEqual(v.projectId, "p-12345"); assert.strictEqual(v.links.specific, true);   // client options project
  v = S.stepsView({ configured: true, source: "db", project_id: "BAD ID", client_options: bad }, {});
  assert.strictEqual(v.links.specific, false);
  v = S.stepsView({ ...SAOK, project_id: "other-proj-9" }, {});
  assert.strictEqual(v.projectId, "p-12345");        // both valid and different: the client options project (what phones use)
});

test("Task 27: step 1 is done only when all four client options are saved", () => {
  const S = require(path.join(__dirname, "../../../smsgw/web/static/fcmsteps.js"));
  const full = { projectId: "example-project-0000", applicationId: "1:0:android:0", apiKey: "FIXTURE-DUMMY-API-KEY", gcmSenderId: "000000000000" };
  assert.strictEqual(S.stepsView({ configured: false, client_options: full }).step1.done, true);
  assert.strictEqual(S.stepsView({ configured: false, client_options: { projectId: "example-project-0000" } }).step1.done, false);
  assert.strictEqual(S.stepsView({ configured: false, client_options: Object.assign({}, full, { apiKey: "" }) }).step1.done, false);
});

test("Task 29: a stored but unusable key makes step 2 failed with the real error and the Reset-first advice", () => {
  const s = { configured: false, source: "db", stored: true, stored_unusable: true, stored_error: "the stored service account could not be decrypted or parsed: press Reset service-account key on this page first", client_options: null };
  const v = require(require("node:path").join(__dirname, "../../../smsgw/web/static/fcmsteps.js")).stepsView(s, {});
  assert.strictEqual(v.step2.done, false); assert.strictEqual(v.step2.failed, true);
  assert.match(v.step2.text, /could not be decrypted/); assert.match(v.step2.text, /Reset/);
  assert.doesNotMatch(v.step2.text, /paste or upload the service-account key and press Validate/);
  assert.match(v.overall, /stored/); assert.doesNotMatch(v.overall, /Complete step 1 and step 2/);
});

// ---- Task 30: step 3 (Verify) and the per-step wizard statuses ----
const SX = require(require("node:path").join(__dirname, "../../../smsgw/web/static/fcmsteps.js"));
const FULL = { configured: true, source: "db", project_id: "demo-proj-1", stored_ts: 1,
  client_options: { projectId: "demo-proj-1", applicationId: "1:1:android:a", apiKey: "K", gcmSenderId: "1" }, last_check: null };

test("step 3 is done only when both files are in AND the key was checked (validated now, or last check ok)", () => {
  assert.strictEqual(SX.stepsView(FULL, {}).step3.done, false);
  assert.strictEqual(SX.stepsView(FULL, { validatedNow: true }).step3.done, true);
  assert.strictEqual(SX.stepsView(Object.assign({}, FULL, { last_check: { ok: true, ts: 5 } }), {}).step3.done, true);
  assert.strictEqual(SX.stepsView(Object.assign({}, FULL, { last_check: { ok: false, ts: 5, error: "x" } }), { validatedNow: true }).step3.done, false);
  assert.strictEqual(SX.stepsView(Object.assign({}, FULL, { client_options: null }), { validatedNow: true }).step3.done, false);
  assert.match(SX.stepsView(FULL, { validatedNow: true }).step3.text, /^✓/);
  assert.match(SX.stepsView(FULL, {}).step3.text, /Re-initialise/);
});

test("wizard statuses: required steps, complete exactly when their own condition holds", () => {
  let w = SX.wizardStatuses(SX.stepsView({ configured: false, source: null, client_options: null }, {}));
  assert.deepStrictEqual(w, [{ kind: "required", state: "todo" }, { kind: "required", state: "todo" }, { kind: "required", state: "todo" }]);
  w = SX.wizardStatuses(SX.stepsView(FULL, {}));
  assert.deepStrictEqual(w.map((x) => x.state), ["complete", "complete", "todo"]);
  w = SX.wizardStatuses(SX.stepsView(FULL, { validatedNow: true }));
  assert.deepStrictEqual(w.map((x) => x.state), ["complete", "complete", "complete"]);
});
