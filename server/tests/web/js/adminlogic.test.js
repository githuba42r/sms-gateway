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

// Task 35: every row action is named with the SAME label the row shows (email for cloud users), never the raw username
test("row action specs use the visible user label, icons are distinct", () => {
  const cloud = { id: "u1", type: "cloud", username: "firebase:AbC123", email: "g@x.co", status: "active", totp_enabled: true };
  const specs = L.actionSpecs(cloud, "me");
  assert.deepStrictEqual(specs.map((s) => s.id), ["details", "block", "disable-2fa"]);
  for (const s of specs) {
    assert.ok(s.label.includes("g@x.co"), s.label);
    assert.ok(!s.label.includes("firebase:"), s.label);
  }
  assert.strictEqual(specs.find((s) => s.id === "disable-2fa").icon, "shield-off");
  assert.strictEqual(specs.find((s) => s.id === "block").icon, "ban");
  const blocked = L.actionSpecs({ id: "u2", type: "cloud", username: "firebase:z", email: "z@x.co", status: "disabled" }, "me");
  assert.strictEqual(blocked.find((s) => s.id === "unblock").icon, "unlock");
  const invited = L.actionSpecs({ id: "u3", type: "local", username: "bob", email: "b@x.co", status: "invited" }, "me");
  assert.ok(invited.every((s) => s.label.includes("bob")));
});

test("row action specs sanitise the label through the supplied cleaner", () => {
  const specs = L.actionSpecs({ id: "u", type: "local", username: "a‮b", status: "active" }, "me", (s) => s.replace(/‮/g, ""));
  assert.ok(specs.every((s) => !s.label.includes("‮")));
});

test("device action specs name the device as the row shows it", () => {
  const blocked = L.deviceActionSpecs({ id: "d1", name: "Pixel", status: "blocked" });
  assert.deepStrictEqual(blocked.map((s) => [s.id, s.icon, s.label]), [["unblock", "unlock", "Unblock device Pixel"], ["remove", "trash", "Remove device Pixel"]]);
  const ok = L.deviceActionSpecs({ id: "d1", name: "Pixel", status: "online" });
  assert.deepStrictEqual(ok.map((s) => [s.id, s.icon]), [["block", "ban"], ["remove", "trash"]]);
  assert.deepStrictEqual(L.deviceActionSpecs({ id: "d1", name: "Pixel", status: "revoked" }).map((s) => s.id), ["remove"]);
  // Task 38: an unregistered device can repair itself, so the admin must be able to block it
  assert.deepStrictEqual(L.deviceActionSpecs({ id: "d1", name: "Pixel", status: "unregistered" }).map((s) => s.id), ["block", "remove"]);
  assert.ok(L.deviceActionSpecs({ id: "d1", name: "Pixel", status: "online" }).every((s) => !("typedName" in s)));
});
