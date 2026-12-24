const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const L = require(path.join(__dirname, "../../../smsgw/web/static/adminlogic.js"));

test("pending accounts offer approve and reject, invited ones resend and revoke", () => {
  assert.deepStrictEqual(L.userActions({ id: "u", status: "pending" }, "me"), ["details", "approve", "reject"]);
  assert.deepStrictEqual(L.userActions({ id: "u", status: "invited" }, "me"), ["details", "resend", "revoke"]);
});

test("active users can be blocked, but never yourself; blocked users can be unblocked", () => {
  assert.ok(L.userActions({ id: "u", status: "active" }, "me").includes("block"));
  assert.ok(!L.userActions({ id: "me", status: "active" }, "me").includes("block"));
  assert.deepStrictEqual(L.userActions({ id: "u", status: "disabled" }, "me"), ["details", "unblock"]);
});

test("two-factor reset only when enabled; rejected can be approved", () => {
  assert.ok(L.userActions({ id: "u", status: "active", totp_enabled: true }, "me").includes("disable-2fa"));
  assert.ok(!L.userActions({ id: "u", status: "active", totp_enabled: false }, "me").includes("disable-2fa"));
  assert.ok(L.userActions({ id: "u", status: "rejected" }, "me").includes("approve"));
});

test("labels: cloud users show their email, disabled shows as blocked", () => {
  assert.strictEqual(L.userLabel({ type: "cloud", email: "g@x.co", username: "firebase:1" }), "g@x.co");
  assert.strictEqual(L.userLabel({ type: "local", email: "a@x.co", username: "alice" }), "alice");
  assert.strictEqual(L.statusLabel({ status: "disabled" }), "blocked");
});
