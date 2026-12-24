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
  const l = S.deepLinks("example-project-id");
  assert.strictEqual(l.specific, true);
  assert.strictEqual(l.firebase, "https://console.firebase.google.com/project/example-project-id/settings/serviceaccounts/adminsdk");
  assert.strictEqual(l.cloud, "https://console.cloud.google.com/iam-admin/serviceaccounts?project=example-project-id");
  assert.strictEqual(l.fcmApi, "https://console.cloud.google.com/apis/library/fcm.googleapis.com?project=example-project-id");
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
