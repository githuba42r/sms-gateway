const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create, wantsForcedSetup } = require(path.join(__dirname, "../../../smsgw/web/static/setupgate.js"));

test("?setup=1 forces the new-authenticator screen only while two-factor is off", () => {
  assert.strictEqual(wantsForcedSetup("?setup=1", { totp_enabled: false }), true);
  assert.strictEqual(wantsForcedSetup("?setup=1", { totp_enabled: true }), false);
  assert.strictEqual(wantsForcedSetup("", { totp_enabled: false }), false);
  assert.strictEqual(wantsForcedSetup("?setup=2", { totp_enabled: false }), false);
  assert.strictEqual(wantsForcedSetup("?x=1&setup=1", { totp_enabled: false }), true);
});

test("skipping needs a second explicit confirmation", () => {
  const g = create();
  assert.strictEqual(g.state(), "forced");
  assert.strictEqual(g.skip(), "confirm");        // first press only asks
  assert.strictEqual(g.state(), "confirm");
  assert.strictEqual(g.back(), "forced");          // changed my mind: still forced
  assert.strictEqual(g.skip(), "confirm");
  assert.strictEqual(g.confirmSkip(), "skipped");
  assert.strictEqual(g.state(), "skipped");
});

test("confirm-skip without the first step does nothing", () => {
  const g = create();
  assert.strictEqual(g.confirmSkip(), "forced");
  assert.strictEqual(g.state(), "forced");
});

test("a finished enrolment ends the gate", () => {
  const g = create();
  g.skip();
  assert.strictEqual(g.enrolled(), "done");
  assert.strictEqual(g.confirmSkip(), "done");
});
