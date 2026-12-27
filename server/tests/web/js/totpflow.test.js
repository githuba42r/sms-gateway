const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create } = require(path.join(__dirname, "../../../smsgw/web/static/totpflow.js"));

function harness(answers) {
  const calls = [], seen = [];
  const ui = {};
  for (const k of ["enrolStarted", "activated", "disabled", "regenerated", "failed"]) {
    ui[k] = (...a) => seen.push([k, ...a]);
  }
  const api = (method, p, body) => {
    calls.push([method, p, body]);
    const a = answers.shift() || { status: 200, ok: true, data: {} };
    return Promise.resolve(a);
  };
  return { flow: create({ api, ui }), calls, seen };
}

test("begin hands the secret and URI to the UI, nothing else keeps it", async () => {
  const h = harness([{ status: 200, ok: true, data: { secret: "S3CR3T", otpauth_uri: "otpauth://totp/x" } }]);
  assert.strictEqual(await h.flow.begin(), true);
  assert.deepStrictEqual(h.calls, [["POST", "/api/v1/account/totp/begin", {}]]);
  assert.deepStrictEqual(h.seen, [["enrolStarted", "S3CR3T", "otpauth://totp/x"]]);
});

test("confirm strips spaces and returns the recovery codes once", async () => {
  const h = harness([{ status: 200, ok: true, data: { recovery_codes: ["a", "b"] } }]);
  await h.flow.confirm(" 123 456 ");
  assert.deepStrictEqual(h.calls[0], ["POST", "/api/v1/account/totp/confirm", { code: "123456" }]);
  assert.deepStrictEqual(h.seen, [["activated", ["a", "b"]]]);
});

test("disable sends the password and the code, or a recovery code with the explicit toggle", async () => {
  const h = harness([{ status: 200, ok: true, data: { ok: true } }, { status: 200, ok: true, data: { ok: true } }]);
  await h.flow.disable("pw", "123 456", false);
  await h.flow.disable("pw", " abcd-efgh ", true);
  assert.deepStrictEqual(h.calls.map((c) => c[2]), [{ password: "pw", code: "123456" }, { password: "pw", recovery_code: "abcd-efgh" }]);
  assert.deepStrictEqual(h.calls.map((c) => c[1]), ["/api/v1/account/totp/disable", "/api/v1/account/totp/disable"]);
  assert.deepStrictEqual(h.seen, [["disabled"], ["disabled"]]);
});

test("regenerate uses the recovery-codes endpoint", async () => {
  const h = harness([{ status: 200, ok: true, data: { recovery_codes: ["c"] } }]);
  await h.flow.regenerate("pw", "123456", false);
  assert.deepStrictEqual(h.calls[0], ["POST", "/api/v1/account/totp/recovery-codes", { password: "pw", code: "123456" }]);
  assert.deepStrictEqual(h.seen, [["regenerated", ["c"]]]);
});

test("a failure is reported with its operation and nothing succeeds", async () => {
  const bad = { status: 403, ok: false, data: { error: "invalid_credentials" } };
  const h = harness([bad]);
  assert.strictEqual(await h.flow.disable("pw", "000000", false), false);
  assert.deepStrictEqual(h.seen, [["failed", "disable", bad]]);
});

test("a second click while a request runs is ignored", async () => {
  const h = harness([{ status: 200, ok: true, data: { secret: "s", otpauth_uri: "u" } }]);
  const a = h.flow.begin(), b = h.flow.begin();
  assert.strictEqual(await b, false);
  await a;
  assert.strictEqual(h.calls.length, 1);
  await h.flow.begin();                                  // free again afterwards
  assert.strictEqual(h.calls.length, 2);
});

test("confirm: a 202 pending answer goes to ui.pending (nothing activated, no recovery codes yet)", async () => {
  const seen = [];
  const ui = { activated: (...a) => seen.push(["activated", ...a]), pending: (d) => seen.push(["pending", d]), failed: () => {} };
  const api = () => Promise.resolve({ status: 202, ok: true, data: { pending: true, email: "j***@example.com", expires_in: 28800 } });
  const flow = create({ api, ui });
  assert.strictEqual(await flow.confirm("123456"), true);
  assert.deepStrictEqual(seen, [["pending", { pending: true, email: "j***@example.com", expires_in: 28800 }]]);
});

test("disable: with no password the body is empty (confirmed by an emailed link), and a 202 goes to ui.pending with the op", async () => {
  const seen = [], calls = [];
  const ui = { disabled: () => seen.push(["disabled"]), pending: (d, op) => seen.push(["pending", d.pending, op]), failed: () => {} };
  const api = (m, p, b) => { calls.push([m, p, b]); return Promise.resolve({ status: 202, ok: true, data: { pending: true } }); };
  const flow = create({ api, ui });
  assert.strictEqual(await flow.disable(), true);
  assert.deepStrictEqual(calls, [["POST", "/api/v1/account/totp/disable", {}]]);
  assert.deepStrictEqual(seen, [["pending", true, "disable"]]);
});
