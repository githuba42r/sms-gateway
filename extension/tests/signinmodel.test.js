"use strict";
const test = require("node:test");
const assert = require("node:assert");
const M = require("../src/signinmodel.js");

const run = (events, s = M.initial()) => events.reduce((a, e) => M.reduce(a, e), s);
const waiting = () => run([{ type: "start" }, { type: "started", number: 47, expires_in: 120 }]);

test("happy path: form -> starting -> waiting -> completing -> done", () => {
  let s = M.initial(); assert.strictEqual(s.phase, "form");
  s = M.reduce(s, { type: "start" }); assert.strictEqual(s.phase, "starting");
  s = M.reduce(s, { type: "started", number: 47, expires_in: 120 });
  assert.deepStrictEqual([s.phase, s.number, s.remaining, s.resendIn], ["waiting", 47, 120, 30]);
  s = M.reduce(s, M.statusEvent("pending")); assert.strictEqual(s.phase, "waiting");
  s = M.reduce(s, M.statusEvent("approved")); assert.strictEqual(s.phase, "completing");
  s = M.reduce(s, { type: "completed" }); assert.strictEqual(s.phase, "done");
});

test("status mapping", () => {
  assert.deepStrictEqual(M.statusEvent("approved"), { type: "approved" });
  assert.deepStrictEqual(M.statusEvent("awaiting_code"), { type: "approved" });
  for (const r of ["denied", "expired", "cancelled", "superseded", "suspended"]) {
    const s = run([M.statusEvent(r)], waiting());
    assert.strictEqual(s.phase, "failed"); assert.strictEqual(s.reason, r); assert.strictEqual(s.message, M.MESSAGES[r]);
  }
  assert.strictEqual(run([M.statusEvent("weird")], waiting()).reason, "unknown");
});

test("countdown expires the request at 0 and resend unlocks after the cooldown", () => {
  let s = waiting();
  assert.ok(!M.canResend(s));
  for (let i = 0; i < 30; i++) { s = M.reduce(s, { type: "tick" }); }
  assert.ok(M.canResend(s)); assert.strictEqual(s.remaining, 90);
  s = M.reduce(s, { type: "resendOk", resend_in: 30 }); assert.ok(!M.canResend(s));
  for (let i = 0; i < 90; i++) { s = M.reduce(s, { type: "tick" }); }
  assert.strictEqual(s.phase, "failed"); assert.strictEqual(s.reason, "expired"); assert.strictEqual(M.clock(s.remaining), "0:00");
});

test("TOTP branch: approved -> code -> rejected stays -> completed", () => {
  let s = run([{ type: "approved" }, { type: "totpRequired", emailRecovery: true }], waiting());
  assert.strictEqual(s.phase, "code"); assert.ok(s.emailRecovery);
  s = M.reduce(s, { type: "codeRejected", message: "bad" }); assert.strictEqual(s.phase, "code"); assert.strictEqual(s.codeError, "bad");
  s = M.reduce(s, { type: "completed" }); assert.strictEqual(s.phase, "done");
});

test("cancel, restart and a failed start return to usable states", () => {
  assert.strictEqual(run([{ type: "cancel" }], waiting()).reason, "cancelled");
  assert.strictEqual(run([{ type: "cancel" }]).phase, "form");
  const f = run([{ type: "cancel" }, { type: "reset" }], waiting()); assert.strictEqual(f.phase, "form");
  const e = run([{ type: "start" }, { type: "startFailed", message: "no" }]); assert.deepStrictEqual([e.phase, e.message], ["form", "no"]);
});

test("a finished sign-in cannot be failed or ticked afterwards, and resume restores the countdown", () => {
  const d = run([{ type: "approved" }, { type: "completed" }], waiting());
  assert.strictEqual(M.reduce(d, { type: "failed", reason: "expired" }).phase, "done");
  assert.strictEqual(M.reduce(d, { type: "tick" }).phase, "done");
  const r = M.reduce(M.initial(), { type: "resume", number: 12, remaining: 77, resend_in: 0 });
  assert.deepStrictEqual([r.phase, r.number, r.remaining, M.canResend(r)], ["waiting", 12, 77, true]);
});

test("messages give no enumeration hints", () => {
  for (const m of Object.values(M.MESSAGES)) { assert.ok(!/no account|no phone|not found|unknown (user|account)|registered/i.test(m), m); }
});

test("account sign-in: form -> authorizing -> exchanging -> done, with the progress messages", () => {
  let s = M.reduce(M.initial(), { type: "oauthStart" });
  assert.deepStrictEqual([s.phase, s.message, M.isBusy(s)], ["authorizing", M.MESSAGES.authorizing, true]);
  s = M.reduce(s, { type: "oauthAuthorized" });
  assert.deepStrictEqual([s.phase, s.message, M.isBusy(s)], ["exchanging", M.MESSAGES.exchanging, true]);
  s = M.reduce(s, { type: "completed" });
  assert.deepStrictEqual([s.phase, M.isBusy(s)], ["done", false]);
});

test("account sign-in failures return to the form with the reason; a phone start cannot interleave", () => {
  const a = run([{ type: "oauthStart" }, { type: "oauthFailed", message: "The sign-in window was closed before signing in finished." }]);
  assert.deepStrictEqual([a.phase, a.message], ["form", "The sign-in window was closed before signing in finished."]);
  const b = run([{ type: "oauthStart" }, { type: "oauthAuthorized" }, { type: "oauthFailed" }]);
  assert.deepStrictEqual([b.phase, b.message], ["form", M.MESSAGES.unknown]);
  assert.strictEqual(run([{ type: "oauthStart" }, { type: "start" }]).phase, "authorizing", "no phone start while the window is open");
  assert.strictEqual(run([{ type: "start" }, { type: "oauthStart" }]).phase, "starting", "no account sign-in while a phone start runs");
  assert.strictEqual(run([{ type: "oauthAuthorized" }]).phase, "form", "authorized only means something while authorizing");
  assert.strictEqual(run([{ type: "oauthFailed", message: "x" }], waiting()).phase, "waiting", "a stray failure leaves the phone flow alone");
  assert.strictEqual(run([{ type: "oauthStart" }, { type: "cancel" }]).phase, "authorizing", "closing the window is the cancel");
  assert.strictEqual(run([{ type: "completed" }]).phase, "form", "nothing completes from the idle form");
  assert.strictEqual(run([{ type: "oauthStart" }, { type: "oauthFailed", message: "m" }, { type: "oauthStart" }]).phase, "authorizing", "retry");
  assert.strictEqual(run([{ type: "oauthStart" }], run([{ type: "cancel" }], waiting())).phase, "authorizing", "from failed too");
});
