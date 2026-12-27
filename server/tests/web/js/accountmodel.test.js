const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const M = require(path.join(__dirname, "../../../smsgw/web/static/accountmodel.js"));

test("second factor: an explicit toggle wins, without one the shape decides", () => {
  assert.deepStrictEqual(M.factor("", false), {});
  assert.deepStrictEqual(M.factor("  ", undefined), {});
  assert.deepStrictEqual(M.factor("123 456", false), { code: "123456" });
  assert.deepStrictEqual(M.factor("123456", true), { recovery_code: "123456" });
  assert.deepStrictEqual(M.factor("abcd-efgh", false), { code: "abcd-efgh" });   // the toggle says code: sent as typed (minus spaces)
  assert.deepStrictEqual(M.factor("123456", undefined), { code: "123456" });
  assert.deepStrictEqual(M.factor(" abcd-efgh ", undefined), { recovery_code: "abcd-efgh" });
});

test("password change: current, length, confirmation, code when two-factor is on", () => {
  assert.deepStrictEqual(M.passwordChange({ current: "", next: "long enough" }), { error: "current_required" });
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "short" }), { error: "too_short" });
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "y".repeat(1025) }), { error: "too_long" });
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "long enough", confirm: "long enougH" }), { error: "mismatch" });
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "long enough", confirm: "long enough", totpOn: true }),
    { error: "code_required" });
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "long enough", confirm: "long enough", totpOn: true, code: "111 222", recovery: false }),
    { body: { current_password: "x", new_password: "long enough", confirm_password: "long enough", code: "111222" } });
  // the page form without a confirmation field sends none (the server only checks it when present)
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "long enough" }),
    { body: { current_password: "x", new_password: "long enough" } });
  // two-factor off: a stray code is not sent
  assert.deepStrictEqual(M.passwordChange({ current: "x", next: "long enough", confirm: "long enough", code: "123456" }),
    { body: { current_password: "x", new_password: "long enough", confirm_password: "long enough" } });
});

test("confirmed by an emailed link (byEmail): no current password and no code are asked or sent", () => {
  assert.deepStrictEqual(M.passwordChange({ current: "", next: "long enough", confirm: "long enough", byEmail: true, totpOn: true }),
    { body: { new_password: "long enough", confirm_password: "long enough" } });
  assert.deepStrictEqual(M.passwordChange({ next: "short", byEmail: true }), { error: "too_short" });
  assert.deepStrictEqual(M.emailChange({ email: " a@b.co ", byEmail: true, totpOn: true }), { body: { new_email: "a@b.co" } });
  assert.deepStrictEqual(M.emailChange({ email: "a@b.co" }), { error: "current_required" });
  const cur = { display_name: "", username: "bob" };
  assert.deepStrictEqual(M.profileChange({ displayName: "", username: "bobby", current: cur, hasPassword: true, totpOn: true, byEmail: true }),
    { body: { username: "bobby" } });
  assert.deepStrictEqual(M.profileChange({ displayName: "", username: "bobby", current: cur, hasPassword: true }), { error: "current_required" });
});

test("password reset: confirmation required, the code only once the page asked for it", () => {
  assert.deepStrictEqual(M.passwordReset({ token: "t", next: "long enough" }), { error: "mismatch" });
  assert.deepStrictEqual(M.passwordReset({ token: "t", next: "short", confirm: "short" }), { error: "too_short" });
  assert.deepStrictEqual(M.passwordReset({ token: "t", next: "long enough", confirm: "long enough", code: "123456" }),
    { body: { token: "t", new_password: "long enough", confirm_password: "long enough" } });
  assert.deepStrictEqual(M.passwordReset({ token: "t", next: "long enough", confirm: "long enough", codeShown: true }),
    { error: "code_required" });
  assert.deepStrictEqual(M.passwordReset({ token: "t", next: "long enough", confirm: "long enough", codeShown: true,
    code: "abcd-efgh", recovery: true }),
    { body: { token: "t", new_password: "long enough", confirm_password: "long enough", recovery_code: "abcd-efgh" } });
});

test("email change: address, password, code", () => {
  assert.deepStrictEqual(M.emailChange({ email: "nope", password: "p" }), { error: "email_invalid" });
  assert.deepStrictEqual(M.emailChange({ email: "a@b.co", password: "" }), { error: "current_required" });
  assert.deepStrictEqual(M.emailChange({ email: " a@b.co ", password: "p", totpOn: true }), { error: "code_required" });
  assert.deepStrictEqual(M.emailChange({ email: " a@b.co ", password: "p", totpOn: true, code: "123456", recovery: false }),
    { body: { new_email: "a@b.co", password: "p", code: "123456" } });
});

test("server error codes become sentences", () => {
  const r = (status, data) => ({ status, ok: false, data });
  assert.match(M.errorMessage("password", r(422, { error: "password_mismatch" })), /not the same/);
  assert.match(M.errorMessage("password", r(403, { error: "invalid_credentials" })), /^Current password or code/);
  assert.match(M.errorMessage("email", r(403, { error: "invalid_credentials" })), /^Password or code/);
  assert.match(M.errorMessage("reset", r(400, { error: "invalid_or_expired" })), /already used or has expired/);
  assert.match(M.errorMessage("reset", r(401, { error: "totp_required" })), /authenticator/);
  assert.match(M.errorMessage("reset", r(403, { error: "invalid_code" })), /not accepted/);
  assert.match(M.errorMessage("reset", r(422, { error: "invalid_password", detail: "password must be 8-1024 characters" })),
    /not allowed: password must be 8-1024 characters\.$/);
  assert.match(M.errorMessage("reset", r(429, { error: "rate_limited" })), /Too many/);
  assert.match(M.errorMessage("email", r(409, { error: "smtp_not_configured" })), /cannot send email/);
  assert.match(M.errorMessage("totp-on", r(0, null)), /Network error/);
  assert.strictEqual(M.errorMessage("x", r(500, { error: "boom", detail: "d" })), "boom: d");
  assert.strictEqual(M.localMessage("mismatch"), "The two new passwords are not the same.");
});

test("account facts: sign-in methods, email, two-factor", () => {
  assert.deepStrictEqual(M.signInMethods({ has_password: true, google: true, phone: true }), ["Password", "Google", "Phone sign-in"]);
  assert.deepStrictEqual(M.signInMethods({ google: true }), ["Google"]);
  assert.deepStrictEqual(M.signInMethods({}), ["None"]);
  assert.strictEqual(M.emailText({ email: null }), "none");
  assert.strictEqual(M.emailText({ email: "a@b.co", email_verified: true }), "a@b.co (verified)");
  assert.strictEqual(M.emailText({ email: "a@b.co", email_verified: false }), "a@b.co (not verified)");
  assert.strictEqual(M.twoFactorText({ totp_enabled: false }), "off");
  assert.strictEqual(M.twoFactorText({ totp_enabled: true, recovery_codes_remaining: 1 }), "on (1 recovery code left)");
  assert.strictEqual(M.twoFactorText({ totp_enabled: true, recovery_codes_remaining: 8 }), "on (8 recovery codes left)");
  assert.strictEqual(M.twoFactorText(null), "unknown");
});

test("the recovery-email hint is for administrators with a password and no verified address", () => {
  assert.match(M.emailHint({ role: "admin", has_password: true, email: null }), /^Add an email address/);
  assert.match(M.emailHint({ role: "admin", has_password: true, email: "a@b.co", email_verified: false }), /not verified/);
  assert.strictEqual(M.emailHint({ role: "admin", has_password: true, email: "a@b.co", email_verified: true }), null);
  assert.strictEqual(M.emailHint({ role: "user", has_password: true, email: null }), null);
  assert.strictEqual(M.emailHint({ role: "admin", has_password: false, email: null }), null);
});

test("settings outcomes: applied is Saved, a 202 is Pending with the masked address and the link lifetime", () => {
  assert.deepStrictEqual(M.outcome("password", { status: 200, ok: true, data: { ok: true } }),
    { pending: false, kind: "ok", text: "Saved: your password. Every other browser was signed out." });
  const p = M.outcome("password", { status: 202, ok: true, data: { pending: true, email: "j***@example.com", expires_in: 28800 } });
  assert.strictEqual(p.pending, true);
  assert.strictEqual(p.kind, "warn");
  assert.strictEqual(p.text, "Pending: a confirmation link was sent to j***@example.com. Nothing changes until you open it. The change is dropped after 8 hours.");
  assert.match(M.pendingText({ email: "n***@example.com", expires_in: 86400 }), /dropped after 24 hours\.$/);
  assert.match(M.pendingText({}), /dropped after 8 hours\.$/);
  assert.match(M.pendingText({}), /sent to your email address\./);
  assert.strictEqual(M.outcome("two-factor-on", { status: 200, data: {} }).text, "Saved: two-factor authentication is on.");
});

test("report writes the status node and flashes; null clears it", () => {
  const classes = new Set(), node = { textContent: "", classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) } };
  const flashed = [];
  M.report(node, M.outcome("password", { status: 202, data: { email: "a***@b.co" } }), (t, k) => flashed.push([t, k]));
  assert.ok(node.textContent.startsWith("Pending: ") && classes.has("is-warn") && flashed[0][1] === "warn");
  M.report(node, M.outcome("name", { status: 200, data: {} }), (t, k) => flashed.push([t, k]));
  assert.strictEqual(node.textContent, "Saved: your display name.");
  assert.ok(!classes.has("is-warn") && flashed[1][1] === "ok");
  M.report(node, null, (t, k) => flashed.push([t, k]));
  assert.strictEqual(node.textContent, "");
  assert.strictEqual(flashed.length, 2);
});

test("a dead confirmation link gets its own message", () => {
  assert.match(M.errorMessage("approve", { status: 400, data: { error: "invalid_or_expired" } }), /8 hours/);
  assert.match(M.errorMessage("password", { status: 409, data: { error: "email_not_sent" } }), /nothing was changed/);
});
