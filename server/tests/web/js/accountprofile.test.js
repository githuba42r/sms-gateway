// Display name / username (own account dialog) and the administrator's "Edit details" card: accountmodel.js
const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const M = require(path.join(__dirname, "../../../smsgw/web/static/accountmodel.js"));

const CUR = { display_name: "Alice", username: "alice" };

test("own profile: only what changed is sent; a display name needs no password", () => {
  assert.deepStrictEqual(M.profileChange({ displayName: " Alice ", username: "alice", current: CUR, hasPassword: true }), { none: true });
  assert.deepStrictEqual(M.profileChange({ displayName: "Al", username: "alice", current: CUR, hasPassword: true }),
    { body: { display_name: "Al" } });
  assert.deepStrictEqual(M.profileChange({ displayName: "  ", username: "alice", current: CUR }), { body: { display_name: null } });
});

test("own profile: a rename needs the password, and a code with two-factor on", () => {
  const base = { displayName: "Alice", username: " alice2 ", current: CUR, hasPassword: true };
  assert.deepStrictEqual(M.profileChange(base), { error: "current_required" });
  assert.deepStrictEqual(M.profileChange(Object.assign({ password: "pw" }, base)), { body: { username: "alice2", password: "pw" } });
  assert.deepStrictEqual(M.profileChange(Object.assign({ password: "pw", totpOn: true }, base)), { error: "code_required" });
  assert.deepStrictEqual(M.profileChange(Object.assign({ password: "pw", totpOn: true, code: "123 456", recovery: false }, base)),
    { body: { username: "alice2", password: "pw", code: "123456" } });
  // a Google-only account (no password) renames without one
  assert.deepStrictEqual(M.profileChange({ displayName: "", username: "gina", current: { username: "firebase:uid-1" } }),
    { body: { username: "gina" } });
});

test("name rules mirror the server", () => {
  const v = (d, u) => M.profileChange({ displayName: d, username: u, current: CUR, password: "x", hasPassword: true });
  assert.deepStrictEqual(v("x".repeat(101), "alice"), { error: "name_too_long" });
  assert.deepStrictEqual(v("a\nb", "alice"), { error: "name_control" });
  assert.deepStrictEqual(v("a\u202eb", "alice"), { error: "name_control" });
  assert.deepStrictEqual(v("Zoë", "  "), { error: "username_required" });
  assert.deepStrictEqual(v("Zoë", "x".repeat(151)), { error: "username_too_long" });
  assert.deepStrictEqual(v("Zoë", "Firebase:me"), { error: "username_reserved" });
  assert.ok(M.localMessage("name_too_long").includes("100"));
});

test("admin profile: changed fields only; an email can be replaced, not removed", () => {
  const cur = { display_name: null, username: "bob", email: "bob@example.com" };
  assert.deepStrictEqual(M.adminProfile({ displayName: "", username: "bob", email: "BOB@example.com", current: cur }), { none: true });
  assert.deepStrictEqual(M.adminProfile({ displayName: "Bob B", username: "bobby", email: "bob@example.com", current: cur }),
    { body: { display_name: "Bob B", username: "bobby" } });
  assert.deepStrictEqual(M.adminProfile({ displayName: "", username: "bob", email: " new@example.com ", current: cur }),
    { body: { email: "new@example.com" } });
  assert.deepStrictEqual(M.adminProfile({ displayName: "", username: "bob", email: "", current: cur }), { error: "email_required" });
  assert.deepStrictEqual(M.adminProfile({ displayName: "", username: "bob", email: "nope", current: cur }), { error: "email_invalid" });
  assert.deepStrictEqual(M.adminProfile({ displayName: "", username: "bob", email: "", current: { username: "bob" } }), { none: true });
});

test("admin profile: what the administrator is told", () => {
  assert.strictEqual(M.adminProfileSaved({ changed: ["username"], email_pending: false }), "Saved.");
  const s = M.adminProfileSaved({ changed: ["email"], email_pending: true, pending_email: "ne***@example.com" });
  assert.ok(s.startsWith("A verification link was sent to the new address (ne***@example.com)"), s);
  assert.ok(s.includes("the current address stays until it is confirmed"), s);
  assert.strictEqual(M.adminProfileSaved({ changed: [] }), "Nothing to change.");
});

test("admin password: always confirmed", () => {
  assert.deepStrictEqual(M.adminPassword({ next: "long enough", confirm: "long enough" }),
    { body: { new_password: "long enough", confirm_password: "long enough" } });
  assert.deepStrictEqual(M.adminPassword({ next: "long enough" }), { error: "mismatch" });
  assert.deepStrictEqual(M.adminPassword({ next: "short", confirm: "short" }), { error: "too_short" });
});

test("the approval link's error messages", () => {
  assert.match(M.errorMessage("approve", { status: 400, data: { error: "invalid_or_expired" } }), /dropped after 8 hours/);
  assert.match(M.errorMessage("approve", { status: 409, data: { error: "enrolment_changed" } }), /Start it again/);
});
test("error codes of the new routes", () => {
  const msg = (e) => M.errorMessage("profile", { status: 409, data: { error: e } });
  assert.match(msg("username_taken"), /username is taken/);
  assert.match(msg("email_taken"), /Another account/);
  assert.match(msg("last_sign_in_method"), /last way to sign in/);
  assert.match(M.errorMessage("profile", { status: 409, data: { error: "smtp_not_configured" } }), /cannot send email/);
  assert.strictEqual(M.googleCountText(0), "none linked");
  assert.strictEqual(M.googleCountText(2), "2 linked");
});
