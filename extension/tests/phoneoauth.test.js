"use strict";
// phoneoauth.js: the assumed server shapes of spec section 9.1, in one place.
const test = require("node:test");
const assert = require("node:assert");
const PO = require("../src/phoneoauth.js");

test("routes and the redirect sentinel", () => {
  assert.strictEqual(PO.START, "/oauth/phone/start");
  assert.strictEqual(PO.statusPath("R2xv/d"), "/oauth/phone/R2xv%2Fd/status");
  assert.strictEqual(PO.completePath("abc"), "/oauth/phone/abc/complete");
  assert.strictEqual(PO.REDIRECT_URI, "urn:smsgw:phone");
  assert.strictEqual(PO.SECRET_HEADER, "X-Login-Secret");
});

test("start body: client_id, identifier, S256 challenge, thumbprint, optional label; nothing else", () => {
  assert.deepStrictEqual(PO.startBody({ clientId: "smsgw-extension", identifier: "me@example.com", challenge: "ch", thumbprint: "tp", label: "Chrome on Linux" }),
    { client_id: "smsgw-extension", identifier: "me@example.com", code_challenge: "ch", code_challenge_method: "S256", key_thumbprint: "tp", label: "Chrome on Linux" });
  assert.ok(!("label" in PO.startBody({ clientId: "c", identifier: "i", challenge: "c", thumbprint: "t" })));
});

test("start answer: the web shape (number_to_match) or the spec's (number); unusable answers are refused", () => {
  const web = { request_id: "R2xvd2luZ1JlcXVlc3QwMQ", number_to_match: 47, expires_in: 120, poll_secret: "UG9sbFNlY3JldA", poll_interval_ms: 2000 };
  assert.deepStrictEqual(PO.parseStart(web), { id: web.request_id, secret: web.poll_secret, number: 47, expiresIn: 120, intervalMs: 2000 });
  const spec = { request_id: "r", number: "09", expires_in: 120, poll_secret: "s" };
  assert.deepStrictEqual(PO.parseStart(spec), { id: "r", secret: "s", number: 9, expiresIn: 120, intervalMs: 2000 });
  assert.strictEqual(PO.parseStart(Object.assign({}, web, { poll_interval_ms: 5 })).intervalMs, 2000, "a silly interval is not used");
  for (const bad of [null, {}, Object.assign({}, web, { poll_secret: "" }), Object.assign({}, web, { request_id: 5 }), Object.assign({}, web, { number_to_match: "<b>" }),
    Object.assign({}, web, { expires_in: 0 }), { request_id: "r", poll_secret: "s", expires_in: 120 }]) {
    assert.strictEqual(PO.parseStart(bad), null, JSON.stringify(bad));
  }
});

test("complete answer: an authorization code, or the TOTP step with the challenge; never a token", () => {
  assert.deepStrictEqual(PO.parseComplete({ code: "abc", expires_in: 60 }), { code: "abc" });
  assert.deepStrictEqual(PO.parseComplete({ totp_required: true, email_recovery: true, challenge: "ch" }), { totp: true, emailRecovery: true, challenge: "ch" });
  assert.deepStrictEqual(PO.parseComplete({ totp_required: true }), { totp: true, emailRecovery: false, challenge: null });
  assert.strictEqual(PO.parseComplete({ token: "smsgw_x" }), null, "a token answer is not part of the contract");
  assert.strictEqual(PO.parseComplete(null), null);
  assert.deepStrictEqual(PO.completeBody({}), {});
  assert.deepStrictEqual(PO.completeBody({ code: "123456" }), { code: "123456" });
  assert.deepStrictEqual(PO.completeBody({ recovery_code: "abcd-efgh", code: "x" }), { recovery_code: "abcd-efgh" });
});

test("terminal statuses end polling; pending does not", () => {
  for (const st of ["approved", "awaiting_code", "denied", "expired", "cancelled", "superseded", "completed", "suspended"]) { assert.ok(PO.isTerminal(st), st); }
  assert.ok(!PO.isTerminal("pending"));
});

test("error wording is generic (no enumeration) and offers no other route", () => {
  const cases = [[404, "phone_signin_disabled"], [422, "invalid_identifier"], [409, "setup_required"], [429, "rate_limited"], [401, "invalid credentials"],
    [410, "expired"], [404, "not_found"], [409, "not_approved"], [422, "bad_label"], [500, "500"], [418, "teapot"]];
  for (const [st, code] of cases) {
    const m = PO.describe(st, code);
    assert.ok(m && !/no account|no phone|registered|API token/i.test(m), m);
  }
  assert.match(PO.describe(404, "phone_signin_disabled"), /does not offer sign-in with your phone/);
  assert.match(PO.describe(429, "rate_limited"), /Too many/);
});
