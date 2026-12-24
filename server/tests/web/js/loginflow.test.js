const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create } = require(path.join(__dirname, "../../../smsgw/web/static/loginflow.js"));

function harness(routes) {
  const calls = [], ev = [];
  const api = (method, url, body) => { calls.push({ method, url, body }); return Promise.resolve(routes(url, body)); };
  const ui = {
    done: () => ev.push(["done"]),
    showSecondStep: () => ev.push(["second"]),
    showFirstStep: (m) => ev.push(["first", m]),
    flash: (m) => ev.push(["flash", m]),
    showRecoveryNotice: (n) => ev.push(["notice", n]),
  };
  return { flow: create({ api, ui, errorText: (r) => (r.data && r.data.error) || "err" }), calls, ev };
}
const ok = (data) => ({ status: 200, ok: true, data });
const bad = (status, data) => ({ status, ok: false, data });

test("password without totp goes straight to done", async () => {
  const h = harness(() => ok({ csrf_token: "c" }));
  await h.flow.submitPassword("a", "b");
  assert.deepStrictEqual(h.ev, [["done"]]);
});

test("totp_required shows second step and keeps the challenge for the code request", async () => {
  const h = harness((url) => url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH" }) : ok({ csrf_token: "c" }));
  await h.flow.submitPassword("a", "b");
  assert.deepStrictEqual(h.ev, [["second"]]);
  await h.flow.submitCode("123 456", false);
  const last = h.calls[1];
  assert.strictEqual(last.url, "/api/v1/auth/login/totp");
  assert.deepStrictEqual(last.body, { challenge: "CH", code: "123456" });
  assert.deepStrictEqual(h.ev[1], ["done"]);
});

test("recovery code is sent as recovery_code and its remaining count is announced before continuing", async () => {
  const h = harness((url) => url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH" })
    : ok({ csrf_token: "c", recovery_codes_remaining: 7 }));
  await h.flow.submitPassword("a", "b");
  await h.flow.submitCode(" abcde-fghjk ", true);
  assert.deepStrictEqual(h.calls[1].body, { challenge: "CH", recovery_code: "abcde-fghjk" });
  assert.deepStrictEqual(h.ev.slice(1), [["notice", 7]]);      // not "done": user must see the count first
  h.flow.continueAfterNotice();
  assert.deepStrictEqual(h.ev[2], ["done"]);
});

test("wrong code flashes and stays on the second step", async () => {
  const h = harness((url) => url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH" })
    : bad(401, { error: "invalid credentials" }));
  await h.flow.submitPassword("a", "b");
  await h.flow.submitCode("000000", false);
  assert.strictEqual(h.ev[1][0], "flash");
  assert.ok(!h.ev.some((e) => e[0] === "done" || e[0] === "first"));
});

test("expired challenge returns to the password step and forgets the challenge", async () => {
  const h = harness((url) => url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH" })
    : bad(401, { error: "challenge_expired" }));
  await h.flow.submitPassword("a", "b");
  await h.flow.submitCode("000000", false);
  assert.strictEqual(h.ev[1][0], "first");
  const n = h.calls.length;
  await h.flow.submitCode("000000", false);          // no challenge any more: no request
  assert.strictEqual(h.calls.length, n);
});

test("failed password and pending approval show messages; empty code is not sent", async () => {
  let h = harness(() => bad(403, { error: "pending_approval" }));
  await h.flow.submitPassword("a", "b");
  assert.match(h.ev[0][1], /approval/);
  h = harness(() => bad(401, { error: "invalid credentials" }));
  await h.flow.submitPassword("a", "b");
  assert.match(h.ev[0][1], /Sign in failed/);
  await h.flow.submitCode("  ", false);
  assert.strictEqual(h.calls.length, 1);
});
