"use strict";
// The extension side of the shared phone sign-in contract (docs/test-vectors-phone-auth.json `contract`; the server replays the same
// section against the real app in server/tests/phoneauth/test_contract.py): the requests client.js shapes and the answers it parses.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");

const K = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "docs", "test-vectors-phone-auth.json"), "utf8")).contract;
const local = {};
globalThis.self = {
  chrome: { storage: {
    local: { get: (k, cb) => cb(Object.assign({}, local)), set: (v, cb) => { Object.assign(local, v); cb && cb(); },
      remove: (k, cb) => { [].concat(k).forEach((x) => delete local[x]); cb && cb(); } },
    session: { get: (k, cb) => cb({}), set: (v, cb) => cb && cb(), remove: (k, cb) => cb && cb() } } }
};
const C = require("../src/client.js");
const M = require("../src/signinmodel.js");
const S = K.server, F = K.fixed;

function serve(answers) {
  const seen = [];
  globalThis.fetch = async (url, init) => {
    seen.push({ url, init });
    const a = answers.length > 1 ? answers.shift() : answers[0];
    return { ok: a.status >= 200 && a.status < 300, status: a.status,
      headers: { get: (h) => (h === "Retry-After" && a.retry_after) || null }, json: async () => a.body };
  };
  return seen;
}
function sameRequest(seen, req, body) {
  assert.strictEqual(seen.url, S + req.path);
  assert.strictEqual(seen.init.method, req.method);
  for (const [h, v] of Object.entries(req.headers || {})) { assert.strictEqual(seen.init.headers[h], v, h); }
  if (body !== undefined) { assert.deepStrictEqual(JSON.parse(seen.init.body), body); }
  assert.strictEqual(seen.init.credentials, "omit");
}

test("methods and start: exact request, answer parsed", async () => {
  let seen = serve([K.methods.response]);
  assert.strictEqual((await C.phoneMethods(S)).phone, true);
  sameRequest(seen[0], K.methods.request);
  seen = serve([K.start.response]);
  const d = await C.phoneStart(S, K.start.request.body.identifier, K.start.request.body.label);
  sameRequest(seen[0], K.start.request, K.start.request.body);
  assert.deepStrictEqual(d, K.start.response.body);
  assert.strictEqual(d.request_id, F.request_id); assert.strictEqual(d.poll_secret, F.poll_secret);
  seen = serve([K.start.disabled]);
  await assert.rejects(C.phoneStart(S, "a@b.c", "x"), (e) => e.code === "phone_signin_disabled" && /does not offer/.test(e.message));
  seen = serve([K.start.invalid_identifier.response]);
  await assert.rejects(C.phoneStart(S, "nobody", "x"), (e) => e.status === 422 && e.code === "invalid_identifier");
});

test("status: exact request; every contract status maps to the right model event", async () => {
  const seen = serve([K.status.responses.pending]);
  assert.deepStrictEqual(await C.phoneStatus(S, F.request_id, F.poll_secret), K.status.responses.pending.body);
  sameRequest(seen[0], K.status.request);
  assert.ok(!seen[0].url.includes(F.poll_secret));
  const want = { pending: "pending", approved: "approved", awaiting_code: "approved", denied: "failed", expired: "failed",
    cancelled: "failed", superseded: "failed", completed: "failed" };
  assert.deepStrictEqual(Object.keys(want).sort(), K.status.statuses.slice().sort());
  for (const s of K.status.statuses) {
    const ev = M.statusEvent(K.status.responses[s].body.status);
    assert.strictEqual(ev.type, want[s], s);
  }
  serve([K.status.responses.wrong_secret]);
  await assert.rejects(C.phonePoll(S, F.request_id, "x", { sleep: async () => {} }), (e) => e.status === 404);
});

test("poll ends on each non-pending contract status", async () => {
  for (const s of K.status.statuses.filter((x) => x !== "pending")) {
    serve([K.status.responses.pending, K.status.responses[s]]);
    const d = await C.phonePoll(S, F.request_id, F.poll_secret, { sleep: async () => {} });
    assert.strictEqual(d.status, s);
  }
});

test("resend and cancel: exact requests and answers", async () => {
  let seen = serve([K.resend.ok]);
  assert.deepStrictEqual(await C.phoneResend(S, F.request_id, F.poll_secret), K.resend.ok.body);
  sameRequest(seen[0], K.resend.request, K.resend.request.body);
  seen = serve([K.resend.too_early]);
  await assert.rejects(C.phoneResend(S, F.request_id, F.poll_secret), (e) => e.status === 429 && e.retryAfter === Number(K.resend.too_early.retry_after));
  seen = serve([K.cancel.response]);
  assert.deepStrictEqual(await C.phoneCancel(S, F.request_id, F.poll_secret), K.cancel.response.body);
  sameRequest(seen[0], K.cancel.request, K.cancel.request.body);
});

test("complete: exact request bodies; token stored; totp answer with challenge; error answers", async () => {
  const k = K.complete;
  const tokenBody = { label: k.token.label, scopes: k.token.scopes, token: k.token.token_prefix + "abc", token_id: "t1" };
  assert.deepStrictEqual(Object.keys(tokenBody).sort(), k.token.keys);
  let seen = serve([{ status: 200, body: tokenBody }]);
  const d = await C.phoneComplete(S, F.request_id, F.poll_secret, k.bodies.replaces);
  sameRequest(seen[0], k.request, k.bodies.replaces);
  assert.strictEqual(local.token, tokenBody.token); assert.strictEqual(local.token_id, "t1"); assert.strictEqual(local.server, S);
  assert.strictEqual(d.label, k.token.label);
  for (const name of ["first", "code", "recovery"]) {
    seen = serve([{ status: 200, body: { challenge: "ch", email_recovery: k.totp.email_recovery, totp_required: true } }]);
    const t = await C.phoneComplete(S, F.request_id, F.poll_secret, k.bodies[name]);
    sameRequest(seen[0], k.request, k.bodies[name]);
    assert.deepStrictEqual(Object.keys(t).sort(), k.totp.keys);
    assert.strictEqual(t.totp_required, true); assert.strictEqual(t.challenge, "ch");
  }
  for (const [name, status] of [["wrong_code", 401], ["not_approved", 409], ["expired", 410]]) {
    serve([k[name]]);
    await assert.rejects(C.phoneComplete(S, F.request_id, F.poll_secret, {}), (e) => e.status === status && e.code === k[name].body.error, name);
  }
});

test("email recovery: the web's endpoint with the challenge from the totp answer", async () => {
  const er = K.email_recovery;
  const seen = serve([{ status: er.response.status, body: { message: "sent", ok: true } }]);
  const d = await C.phoneEmailRecovery(S, "the-challenge");
  sameRequest(seen[0], er.request, { challenge: "the-challenge" });
  assert.deepStrictEqual(Object.keys(JSON.parse(seen[0].init.body)), er.request.body_keys);
  assert.deepStrictEqual(Object.keys(d).sort(), er.response.keys);
  assert.ok(!("X-Login-Secret" in seen[0].init.headers));
});

test("sign out: DELETE /api/v1/tokens/current with the bearer", async () => {
  local.server = S; local.token = "smsgw_t";
  const rc = K.revoke_current;
  const seen = serve([rc.response]);
  assert.deepStrictEqual(await C.signOut(), { revoked: true });
  assert.strictEqual(seen[0].url, S + rc.request.path);
  assert.strictEqual(seen[0].init.method, rc.request.method);
  assert.strictEqual(seen[0].init.headers.Authorization, rc.request.headers.Authorization.replace("<token>", "smsgw_t"));
  assert.ok(!("token" in local));
});
