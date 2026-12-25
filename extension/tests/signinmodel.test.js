"use strict";
// The sign-in tab's state machine (spec 2026-12-26 section 9.3): form, starting, waiting with the number, countdown, resend,
// TOTP, failed, done; the remembered server; focus targets for each step.
const test = require("node:test");
const assert = require("node:assert");
const M = require("../src/signinmodel.js");

const run = (events, s = M.initial({})) => events.reduce((a, e) => M.reduce(a, e), s);
const typed = [{ type: "edit", server: "sms.example.com", identifier: "me@example.com" }];
const waiting = () => run(typed.concat([{ type: "start" }, { type: "started", number: 47, expires_in: 120 }]));

test("first visit: empty fields, focus on the server", () => {
  const s = M.initial({});
  assert.deepStrictEqual([s.phase, s.server, s.identifier, s.message, s.focus], ["form", "", "", "", "server"]);
  assert.strictEqual(M.initial(undefined).focus, "server");
});

test("after sign out the remembered server prefills the field and the focus goes to the email or mobile field", () => {
  // what signOut leaves in storage.local: the server only
  const s = M.initial({ server: "https://sms.example.com" });
  assert.deepStrictEqual([s.phase, s.server, s.identifier, s.focus], ["form", "https://sms.example.com", "", "identifier"]);
});

test("happy path: form -> starting -> waiting (number, countdown) -> completing -> done", () => {
  let s = run(typed);
  assert.deepStrictEqual([s.server, s.identifier], ["sms.example.com", "me@example.com"]);
  s = M.reduce(s, { type: "start" });
  assert.deepStrictEqual([s.phase, s.message, M.isBusy(s)], ["starting", M.MESSAGES.starting, true]);
  s = M.reduce(s, { type: "started", number: 47, expires_in: 120 });
  assert.deepStrictEqual([s.phase, s.number, s.remaining, s.resendIn, M.isBusy(s), M.isLive(s), s.focus], ["waiting", 47, 120, 30, false, true, "title"]);
  assert.strictEqual(M.clock(s.remaining), "2:00");
  s = M.reduce(s, M.statusEvent("pending", { status: "pending", resend_in: 30 })); assert.strictEqual(s.phase, "waiting");
  s = M.reduce(s, M.statusEvent("approved")); assert.deepStrictEqual([s.phase, s.message, M.isBusy(s)], ["completing", M.MESSAGES.completing, true]);
  s = M.reduce(s, { type: "completed" }); assert.deepStrictEqual([s.phase, M.isBusy(s), M.isLive(s), s.focus], ["done", false, false, "close"]);
});

test("status mapping: approved and awaiting_code complete; every refusal fails with its generic message", () => {
  assert.deepStrictEqual(M.statusEvent("approved"), { type: "approved" });
  assert.deepStrictEqual(M.statusEvent("awaiting_code"), { type: "approved" });
  for (const r of ["denied", "expired", "cancelled", "superseded", "suspended"]) {
    const s = run([M.statusEvent(r)], waiting());
    assert.deepStrictEqual([s.phase, s.reason, s.message, s.focus], ["failed", r, M.MESSAGES[r], "restart"]);
  }
  assert.strictEqual(run([M.statusEvent("weird")], waiting()).reason, "unknown");
  assert.strictEqual(run([M.statusEvent("completed")], waiting()).reason, "unknown", "completed elsewhere: the code is not ours");
});

test("countdown: ticks down, expires the request at 0, Resend unlocks after the cooldown", () => {
  let s = waiting();
  assert.ok(!M.canResend(s));
  for (let i = 0; i < 30; i++) { s = M.reduce(s, { type: "tick" }); }
  assert.ok(M.canResend(s)); assert.strictEqual(s.remaining, 90); assert.strictEqual(M.clock(s.remaining), "1:30");
  for (let i = 0; i < 90; i++) { s = M.reduce(s, { type: "tick" }); }
  assert.deepStrictEqual([s.phase, s.reason, M.clock(s.remaining)], ["failed", "expired", "0:00"]);
  assert.strictEqual(M.reduce(s, { type: "tick" }), s, "no ticks after the end");
});

test("the server's resend_in only lengthens the cooldown", () => {
  let s = run(Array(30).fill({ type: "tick" }), waiting());
  assert.ok(M.canResend(s));
  s = M.reduce(s, M.statusEvent("pending", { resend_in: 12 }));
  assert.strictEqual(s.resendIn, 12);
  assert.strictEqual(M.reduce(s, M.statusEvent("pending", { resend_in: 3 })).resendIn, 12);
});

test("resend: a new request with a new number and countdown; a refused resend keeps the old one and waits", () => {
  let s = run(Array(30).fill({ type: "tick" }), waiting());
  s = M.reduce(s, { type: "resend" });
  assert.ok(s.resending && !M.canResend(s));
  assert.strictEqual(M.reduce(s, { type: "resend" }), s, "no double resend");
  assert.strictEqual(M.reduce(s, M.statusEvent("pending", { resend_in: 99 })), s, "the old poll cannot change it");
  const ok = M.reduce(s, { type: "resent", number: 63, expires_in: 120 });
  assert.deepStrictEqual([ok.phase, ok.number, ok.remaining, ok.resendIn, ok.resending, ok.message], ["waiting", 63, 120, 30, false, M.MESSAGES.resent]);
  const no = M.reduce(s, { type: "resendFailed", resend_in: 7, message: "Too many attempts. Wait a minute and try again." });
  assert.deepStrictEqual([no.phase, no.number, no.remaining, no.resendIn, no.resending], ["waiting", 47, 90, 7, false]);
  assert.match(no.message, /Too many/);
  assert.strictEqual(M.reduce(waiting(), { type: "resent", number: 1 }).number, 47, "a resent without a resend is ignored");
});

test("TOTP: approved -> code -> submitted -> rejected stays on the code step -> done", () => {
  let s = run([{ type: "approved" }, { type: "totpRequired", emailRecovery: true }], waiting());
  assert.deepStrictEqual([s.phase, s.emailRecovery, s.codeStep, s.focus, M.isBusy(s), M.isLive(s)], ["code", true, true, "code", false, true]);
  s = M.reduce(s, { type: "codeSubmit" }); assert.deepStrictEqual([s.phase, s.codeStep, M.isBusy(s)], ["completing", true, true]);
  s = M.reduce(s, { type: "codeRejected", message: "That code was not accepted." });
  assert.deepStrictEqual([s.phase, s.codeError, s.focus], ["code", "That code was not accepted.", "code"]);
  s = M.reduce(s, { type: "codeSubmit" }); assert.strictEqual(s.codeError, "");
  s = M.reduce(s, { type: "completed" }); assert.strictEqual(s.phase, "done");
  const noRec = run([{ type: "approved" }, { type: "totpRequired", emailRecovery: false }], waiting());
  assert.strictEqual(noRec.emailRecovery, false, "the recovery link only when the server offers it");
  assert.strictEqual(M.reduce(waiting(), { type: "totpRequired" }).phase, "waiting", "the code step only follows complete");
});

test("cancel from every live step; Start again returns to the form keeping what was typed", () => {
  const live = [waiting(), run([{ type: "approved" }], waiting()), run([{ type: "approved" }, { type: "totpRequired" }], waiting())];
  for (const l of live) {
    const s = M.reduce(l, { type: "cancel" });
    assert.deepStrictEqual([s.phase, s.reason, s.message], ["failed", "cancelled", M.MESSAGES.cancelled]);
    const r = M.reduce(s, { type: "reset" });
    assert.deepStrictEqual([r.phase, r.server, r.identifier, r.number, r.message, r.focus, r.codeStep], ["form", "sms.example.com", "me@example.com", null, "", "start", false]);
  }
  assert.strictEqual(run([{ type: "cancel" }]).phase, "form", "nothing to cancel in the form");
});

test("a refused address or an empty identifier stays in the form with the reason and the focus on the field at fault", () => {
  const a = run([{ type: "edit", server: "http://sms.example.com" }, { type: "invalid", field: "server", message: "Use https://. Plain http:// is not allowed." }]);
  assert.deepStrictEqual([a.phase, a.server, a.message, a.focus], ["form", "http://sms.example.com", "Use https://. Plain http:// is not allowed.", "server"]);
  const b = run([{ type: "edit", server: "sms.example.com" }, { type: "invalid", field: "identifier", message: "Enter your email address or mobile number." }]);
  assert.deepStrictEqual([b.phase, b.focus], ["form", "identifier"]);
});

test("a failed start returns to the form with the reason and keeps what was typed", () => {
  const s = run(typed.concat([{ type: "start" }, { type: "startFailed", message: "Too many attempts. Wait a minute and try again." }]));
  assert.deepStrictEqual([s.phase, s.server, s.identifier, s.message, s.focus], ["form", "sms.example.com", "me@example.com", "Too many attempts. Wait a minute and try again.", "start"]);
  assert.strictEqual(run(typed.concat([{ type: "start" }, { type: "startFailed", field: "identifier" }])).focus, "identifier");
  assert.strictEqual(M.reduce(s, { type: "start" }).phase, "starting", "retry");
});

test("events out of order are ignored; the fields are locked outside the form", () => {
  assert.strictEqual(run([{ type: "approved" }]).phase, "form");
  assert.strictEqual(run([{ type: "completed" }]).phase, "form", "nothing completes from the idle form");
  assert.strictEqual(run([{ type: "started", number: 1 }]).phase, "form", "started only after start");
  assert.strictEqual(run([{ type: "failed", reason: "denied" }]).phase, "form");
  assert.strictEqual(run([{ type: "completed" }], waiting()).phase, "waiting", "no token without complete");
  const busy = run(typed.concat([{ type: "start" }]));
  assert.strictEqual(M.reduce(busy, { type: "start" }), busy, "no second sign-in while one runs");
  assert.strictEqual(M.reduce(busy, { type: "edit", server: "b.example" }).server, "sms.example.com");
  assert.strictEqual(M.reduce(waiting(), { type: "edit", identifier: "x" }).identifier, "me@example.com");
  const done = run([{ type: "approved" }, { type: "completed" }], waiting());
  assert.strictEqual(M.reduce(done, { type: "failed", reason: "expired" }).phase, "done");
  assert.strictEqual(M.reduce(done, { type: "cancel" }).phase, "done");
  assert.strictEqual(M.reduce(done, { type: "nonsense" }), done);
});

test("resume after a reload restores the number and the remaining time", () => {
  const r = M.reduce(M.initial({}), { type: "resume", number: 12, remaining: 77, resend_in: 0 });
  assert.deepStrictEqual([r.phase, r.number, r.remaining, M.canResend(r)], ["waiting", 12, 77, true]);
  assert.strictEqual(M.reduce(waiting(), { type: "resume", number: 1, remaining: 5 }).number, 47);
});

test("messages give no enumeration hints and offer no other sign-in route", () => {
  for (const m of Object.values(M.MESSAGES)) {
    assert.ok(!/no account|no phone|not found|unknown (user|account)|registered/i.test(m), m);
    assert.ok(!/API token|browser window|password|Google/i.test(m), m);
  }
});
