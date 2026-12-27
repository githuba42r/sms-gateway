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

// ---- lost authenticator: email recovery ----
test("second step is told whether email recovery is offered", async () => {
  const seen = [];
  const h1 = create({ api: () => Promise.resolve(ok({ totp_required: true, challenge: "CH", email_recovery: false })),
    ui: { showSecondStep: (offered) => seen.push(offered), flash() {}, done() {}, showFirstStep() {}, showRecoveryNotice() {}, showEmailRecoverySent() {} },
    errorText: () => "e" });
  await h1.submitPassword("a", "b");
  const h2 = create({ api: () => Promise.resolve(ok({ totp_required: true, challenge: "CH", email_recovery: true })),
    ui: { showSecondStep: (offered) => seen.push(offered), flash() {}, done() {}, showFirstStep() {}, showRecoveryNotice() {}, showEmailRecoverySent() {} },
    errorText: () => "e" });
  await h2.submitPassword("a", "b");
  assert.deepStrictEqual(seen, [false, true]);
});

test("requesting the email link posts the challenge and shows the generic 'sent' state", async () => {
  const ev = [], calls = [];
  const api = (method, url, body) => { calls.push({ method, url, body });
    return Promise.resolve(url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH", email_recovery: true }) : { status: 202, ok: true, data: { ok: true } }); };
  const flow = create({ api, errorText: () => "e", ui: { showSecondStep: () => ev.push("second"), flash: (m) => ev.push(["flash", m]),
    done() {}, showFirstStep() {}, showRecoveryNotice() {}, showEmailRecoverySent: () => ev.push("sent") } });
  await flow.requestEmailRecovery();                      // before the password step: nothing to send
  assert.strictEqual(calls.length, 0);
  await flow.submitPassword("a", "b");
  await flow.requestEmailRecovery();
  assert.deepStrictEqual(calls[1], { method: "POST", url: "/api/v1/auth/login/totp/email-recovery", body: { challenge: "CH" } });
  assert.deepStrictEqual(ev, ["second", "sent"]);
});

test("email recovery: an expired challenge returns to the password step, rate limiting is explained", async () => {
  const ev = [];
  let reply = bad(401, { error: "challenge_expired" });
  const api = (method, url) => Promise.resolve(url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH", email_recovery: true }) : reply);
  const flow = create({ api, errorText: (r) => (r.data && r.data.error) || "err", ui: { showSecondStep() {}, flash: (m) => ev.push(["flash", m]),
    done() {}, showFirstStep: (m) => ev.push(["first", m]), showRecoveryNotice() {}, showEmailRecoverySent: () => ev.push("sent") } });
  await flow.submitPassword("a", "b");
  await flow.requestEmailRecovery();
  assert.strictEqual(ev[0][0], "first");
  await flow.submitPassword("a", "b");
  reply = bad(429, { error: "rate_limited" });
  await flow.requestEmailRecovery();
  assert.strictEqual(ev[1][0], "flash");
  assert.match(ev[1][1], /too many|later/i);
  assert.ok(!ev.includes("sent"));
});

// ---- invitation claim banner: Cancel ----
function claimHarness(api) {
  const ev = [];
  const ui = { done: () => {}, flash: (m) => ev.push(["flash", m]), claimBusy: (b) => ev.push(["busy", b]),
               claimCancelled: () => ev.push(["cancelled"]) };
  return { flow: create({ api, ui, errorText: () => "err" }), ev };
}

test("cancelClaim success hides the banner and reports in the status region, control re-enabled", async () => {
  const h = claimHarness(() => Promise.resolve(ok({ ok: true })));
  await h.flow.cancelClaim();
  assert.deepStrictEqual(h.ev.map((e) => e[0]), ["busy", "cancelled", "flash", "busy"]);
  assert.deepStrictEqual(h.ev.filter((e) => e[0] === "busy").map((e) => e[1]), [true, false]);
});

test("cancelClaim network failure (rejecting api) re-enables the control, shows an inline error, keeps the banner", async () => {
  const h = claimHarness(() => Promise.reject(new Error("offline")));
  await h.flow.cancelClaim();
  assert.ok(!h.ev.some((e) => e[0] === "cancelled"));
  assert.deepStrictEqual(h.ev.filter((e) => e[0] === "busy").map((e) => e[1]), [true, false]);
  assert.match(h.ev.find((e) => e[0] === "flash")[1], /Could not cancel the invitation/);
});

test("cancelClaim API failure (not ok / status 0) re-enables the control and keeps the banner", async () => {
  for (const res of [bad(0, null), bad(500, { error: "x" })]) {
    const h = claimHarness(() => Promise.resolve(res));
    await h.flow.cancelClaim();
    assert.ok(!h.ev.some((e) => e[0] === "cancelled"));
    assert.deepStrictEqual(h.ev.filter((e) => e[0] === "busy").map((e) => e[1]), [true, false]);
    assert.match(h.ev.find((e) => e[0] === "flash")[1], /Could not cancel the invitation/);
  }
});

test("cancelClaim survives a throwing api call (synchronous throw)", async () => {
  const h = claimHarness(() => { throw new Error("boom"); });
  await h.flow.cancelClaim();
  assert.deepStrictEqual(h.ev.filter((e) => e[0] === "busy").map((e) => e[1]), [true, false]);
});

test("safeNext / landing: only same-origin paths survive (open-redirect attempts fall back to home)", () => {
  const { safeNext, landing } = require(path.join(__dirname, "../../../smsgw/web/static/loginflow.js"));
  assert.strictEqual(safeNext("/conversations?client_id=smsgw-extension&state=a%20b"), "/conversations?client_id=smsgw-extension&state=a%20b");
  assert.strictEqual(safeNext("/"), "/");
  for (const bad of ["//evil.example/", "/\\evil.example", "https://evil.example/", "javascript:alert(1)", "evil", "", " /x",
                     "/a b", "/a\nb", null, undefined, 5, "/" + "a".repeat(2048)]) {
    assert.strictEqual(safeNext(bad), null, String(bad));
  }
  assert.strictEqual(landing("//evil.example", "user"), "/");
  assert.strictEqual(landing(undefined, "admin"), "/admin/users");
  assert.strictEqual(landing("/tokens", "admin"), "/tokens");
});

test("done receives the sign-in answer (role, link_google), also after the code step and the recovery notice", async () => {
  const seen = [];
  const routes = (url) => url === "/api/v1/auth/login" ? ok({ totp_required: true, challenge: "CH" })
    : ok({ csrf_token: "c", link_google: true, recovery_codes_remaining: 2 });
  const flow = create({ api: (m, u, b) => Promise.resolve(routes(u, b)), errorText: () => "err",
                        ui: { done: (r) => seen.push(r), showSecondStep() {}, showFirstStep() {}, flash() {}, showRecoveryNotice() {} } });
  await flow.submitPassword("a", "b");
  await flow.submitCode("x", true);
  flow.continueAfterNotice();
  assert.strictEqual(seen.length, 1);
  assert.strictEqual(seen[0].data.link_google, true);
  const direct = [];
  const f2 = create({ api: () => Promise.resolve(ok({ account: { role: "admin" } })), errorText: () => "err",
                      ui: { done: (r) => direct.push(r) } });
  await f2.submitPassword("a", "b");
  assert.strictEqual(direct[0].data.account.role, "admin");
});

test("google_required (a correct password of a Google-linked user) says to use the Google button", async () => {
  const h = harness(() => bad(403, { error: "google_required" }));
  await h.flow.submitPassword("a", "b");
  assert.match(h.ev[0][1], /requires Google sign-in/);
});
