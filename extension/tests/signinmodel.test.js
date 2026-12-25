"use strict";
const test = require("node:test");
const assert = require("node:assert");
const M = require("../src/signinmodel.js");

const run = (events, s = M.initial({})) => events.reduce((a, e) => M.reduce(a, e), s);

test("first visit: empty server field, focus on it", () => {
  assert.deepStrictEqual(M.initial({}), { phase: "form", server: "", message: "", focus: "server" });
  assert.deepStrictEqual(M.initial(undefined).focus, "server");
});

test("after sign out the remembered server prefills the field and the focus goes to Sign in", () => {
  // what signOut leaves in storage.local: the server only
  const s = M.initial({ server: "https://sms.example.com" });
  assert.deepStrictEqual([s.phase, s.server, s.focus], ["form", "https://sms.example.com", "signin"]);
});

test("happy path: form -> authorizing -> exchanging -> done, with the progress messages", () => {
  let s = run([{ type: "edit", server: "sms.example.com" }, { type: "start" }]);
  assert.deepStrictEqual([s.phase, s.message, M.isBusy(s), s.server], ["authorizing", M.MESSAGES.authorizing, true, "sms.example.com"]);
  s = M.reduce(s, { type: "authorized" });
  assert.deepStrictEqual([s.phase, s.message, M.isBusy(s)], ["exchanging", M.MESSAGES.exchanging, true]);
  s = M.reduce(s, { type: "completed" });
  assert.deepStrictEqual([s.phase, M.isBusy(s), s.focus], ["done", false, "close"]);
});

test("a refused address stays in the form with the reason and the focus on the field", () => {
  const s = run([{ type: "edit", server: "http://sms.example.com" }, { type: "invalid", message: "Use https://. Plain http:// is not allowed." }]);
  assert.deepStrictEqual([s.phase, s.server, s.message, s.focus], ["form", "http://sms.example.com", "Use https://. Plain http:// is not allowed.", "server"]);
});

test("a failed or cancelled sign-in keeps what was typed and focuses Sign in for a retry", () => {
  for (const at of [[], [{ type: "authorized" }]]) {
    const s = run([{ type: "edit", server: "My.Server.example/x" }, { type: "start" }].concat(at, [{ type: "failed", message: "The sign-in window was closed before signing in finished." }]));
    assert.deepStrictEqual([s.phase, s.server, s.message, s.focus], ["form", "My.Server.example/x", "The sign-in window was closed before signing in finished.", "signin"]);
    assert.strictEqual(M.reduce(s, { type: "start" }).phase, "authorizing", "retry");
  }
  assert.strictEqual(run([{ type: "start" }, { type: "failed" }]).message, M.MESSAGES.unknown);
});

test("events out of order are ignored", () => {
  assert.strictEqual(run([{ type: "authorized" }]).phase, "form");
  assert.strictEqual(run([{ type: "completed" }]).phase, "form", "nothing completes from the idle form");
  assert.strictEqual(run([{ type: "failed", message: "x" }]).message, "");
  const busy = run([{ type: "edit", server: "a.example" }, { type: "start" }]);
  assert.strictEqual(M.reduce(busy, { type: "start" }), busy, "no second sign-in while one runs");
  assert.strictEqual(M.reduce(busy, { type: "edit", server: "b.example" }).server, "a.example", "the field is locked while busy");
  const done = run([{ type: "start" }, { type: "completed" }]);
  assert.strictEqual(M.reduce(done, { type: "failed" }).phase, "done");
  assert.strictEqual(M.reduce(done, { type: "nonsense" }), done);
});
