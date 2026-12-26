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
