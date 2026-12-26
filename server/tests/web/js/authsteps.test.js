const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const S = require(path.join(__dirname, "../../../smsgw/web/static/authsteps.js"));

const base = { firebase_enabled: false, firebase_configured: false, project_id: null, signup_enabled: true,
               signup_requires_approval: true };

test("deep links only for a well-formed project id", () => {
  const l = S.deepLinks("my-proj-12345");
  assert.strictEqual(l.specific, true);
  assert.strictEqual(l.providers, "https://console.firebase.google.com/project/my-proj-12345/authentication/providers");
  assert.strictEqual(l.general, "https://console.firebase.google.com/project/my-proj-12345/settings/general");
  assert.strictEqual(l.domains, "https://console.firebase.google.com/project/my-proj-12345/authentication/settings");
  for (const bad of ["../x", "a b", "Proj-12345", "x".repeat(40), "a\"><script>", "", null, undefined, 5]) {
    const g = S.deepLinks(bad);
    assert.strictEqual(g.specific, false, String(bad));
    assert.ok(g.providers.includes("/project/_/"), String(bad));
  }
});

test("local sign-in line is always done", () => {
  assert.strictEqual(S.view(base, {}).local.done, true);
  assert.match(S.view(base, {}).local.text, /cannot be turned off/);
});

test("signup line states policy and invitation delivery", () => {
  assert.match(S.view(base, { smtp: true }).signup.text, /Signup is open.*wait for your approval.*invitation emails are sent/);
  assert.match(S.view({ ...base, signup_enabled: false }, { smtp: false }).signup.text, /invite only.*copy its one-time invitation link/);
  assert.match(S.view({ ...base, signup_requires_approval: false }, {}).signup.text, /active immediately/);
});

test("google lines: nothing done, then config saved, then enabled, then login page", () => {
  let v = S.view(base, { sdkVendored: true, publicEnabled: false });
  assert.deepStrictEqual([v.gConfig.done, v.gEnabled.done, v.gLogin.done, v.allDone], [false, false, false, false]);
  const saved = { ...base, firebase_configured: true, project_id: "my-proj-12345" };
  v = S.view(saved, { sdkVendored: true, publicEnabled: false });
  assert.deepStrictEqual([v.gConfig.done, v.gEnabled.done, v.gLogin.done], [true, false, false]);
  assert.match(v.gConfig.text, /my-proj-12345/);
  v = S.view({ ...saved, firebase_enabled: true }, { sdkVendored: true, publicEnabled: true });
  assert.deepStrictEqual([v.gConfig.done, v.gEnabled.done, v.gLogin.done, v.allDone], [true, true, true, true]);
  assert.match(v.gLogin.text, /Sign in with Google/);
});

test("enabled without a complete config is reported as incomplete", () => {
  const v = S.view({ ...base, firebase_enabled: true }, { sdkVendored: true, publicEnabled: false });
  assert.strictEqual(v.gEnabled.done, false);
  assert.match(v.gEnabled.text, /incomplete/);
});

test("missing SDK bundle blocks the last line with the fix", () => {
  const v = S.view({ ...base, firebase_enabled: true, firebase_configured: true, project_id: "my-proj-12345" },
                   { sdkVendored: false, publicEnabled: true });
  assert.strictEqual(v.gLogin.done, false);
  assert.match(v.gLogin.text, /vendor_firebase\.sh/);
  assert.strictEqual(v.allDone, false);
});

test("three signup policies map to the two stored booleans", () => {
  assert.equal(S.signupPolicy({ signup_enabled: true, signup_requires_approval: false }), "anyone");
  assert.equal(S.signupPolicy({ signup_enabled: true, signup_requires_approval: true }), "approval");
  assert.equal(S.signupPolicy({ signup_enabled: false, signup_requires_approval: true }), "invite");
  assert.deepEqual(S.signupBody("anyone"), { signup_enabled: true, signup_requires_approval: false });
  assert.deepEqual(S.signupBody("approval"), { signup_enabled: true, signup_requires_approval: true });
  assert.deepEqual(S.signupBody("invite"), { signup_enabled: false, signup_requires_approval: false });
  assert.equal(S.signupBody("bogus"), null);
});
