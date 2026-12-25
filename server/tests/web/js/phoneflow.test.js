const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const F = require(path.join(__dirname, "../../../smsgw/web/static/phoneflow.js"));

// fake timers: run() advances the clock and fires due callbacks in order
function clock() {
  let now = 0, seq = 0;
  const q = new Map();
  return {
    set(fn, ms) { const id = ++seq; q.set(id, { at: now + ms, fn }); return id; },
    clear(id) { q.delete(id); },
    now: () => now,
    pending: () => q.size,
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        let next = null;
        for (const [id, t] of q) { if (t.at <= end && (!next || t.at < next[1].at)) { next = [id, t]; } }
        if (!next) { break; }
        q.delete(next[0]);
        now = next[1].at;
        await next[1].fn();
        await new Promise((r) => setImmediate(r));
      }
      now = end;
    },
  };
}
const ok = (data) => ({ status: 200, ok: true, data });
const bad = (status, data, retryAfter) => ({ status, ok: false, data, retryAfter });
const START = ok({ request_id: "R".repeat(22), number_to_match: 47, expires_in: 120, poll_secret: "S".repeat(43), poll_interval_ms: 2000 });

function harness(route) {
  const T = clock(), calls = [], ev = [];
  const api = (method, url, body, headers) => {
    calls.push({ method, url, body, headers });
    return Promise.resolve(route(method, url, body, calls));
  };
  const ui = {};
  for (const k of ["waiting", "tick", "announce", "outcome", "totp", "totpSent", "flash", "done", "busy", "backToForm"]) {
    ui[k] = (...a) => ev.push([k, ...a]);
  }
  return { flow: F.create({ api, timers: T, ui }), T, calls, ev };
}
const kinds = (ev, k) => ev.filter((e) => e[0] === k);

test("fmtClock, numberView, tooMany", () => {
  assert.strictEqual(F.fmtClock(107), "1:47");
  assert.strictEqual(F.fmtClock(120), "2:00");
  assert.strictEqual(F.fmtClock(9.2), "0:10");
  assert.strictEqual(F.fmtClock(-3), "0:00");
  assert.deepStrictEqual(F.numberView(47), { text: "47", label: "Number to match: 47" });
  assert.deepStrictEqual(F.numberView(7), { text: "--", label: "Number to match: --" });
  assert.strictEqual(F.tooMany(61), "Too many attempts. Try again in 2 minutes, or use the Password tab.");
  assert.strictEqual(F.tooMany(30), "Too many attempts. Try again in 1 minute, or use the Password tab.");
});

test("tablist keyboard model and tab view", () => {
  assert.strictEqual(F.tabKey("ArrowRight", 0, 2), 1);
  assert.strictEqual(F.tabKey("ArrowRight", 1, 2), 0);
  assert.strictEqual(F.tabKey("ArrowLeft", 0, 2), 1);
  assert.strictEqual(F.tabKey("Home", 1, 2), 0);
  assert.strictEqual(F.tabKey("End", 0, 2), 1);
  assert.strictEqual(F.tabKey("Enter", 0, 2), null);
  assert.strictEqual(F.tabKey("ArrowRight", 5, 2), null);
  assert.strictEqual(F.tabsModel(false), null);
  const m = F.tabsModel(true);
  assert.deepStrictEqual(m.map((t) => [t.id, t.selected, t.tabindex, t.panelHidden]),
                         [["phone", true, 0, false], ["password", false, -1, true]]);
  assert.deepStrictEqual(F.tabsModel(true, "password").map((t) => t.selected), [false, true]);
});

test("start -> pending polls -> approved -> complete -> done; secret only in the header", async () => {
  let polls = 0;
  const h = harness((m, url) => {
    if (url.endsWith("/start")) { return START; }
    if (url.endsWith("/status")) { polls += 1; return ok({ status: polls < 3 ? "pending" : "approved", expires_in: 120 - 2 * polls, resend_in: 0 }); }
    if (url.endsWith("/complete")) { return ok({ account: { role: "user" }, csrf_token: "c" }); }
  });
  await h.flow.start(" alice@example.com ");
  assert.deepStrictEqual(h.calls[0].body, { identifier: "alice@example.com", client: "web" });
  assert.deepStrictEqual(kinds(h.ev, "waiting")[0][1], { text: "47", label: "Number to match: 47" });
  await h.T.advance(6000);
  assert.strictEqual(polls, 3);
  assert.ok(kinds(h.ev, "done").length === 1);
  for (const c of h.calls.slice(1)) {
    assert.ok(!c.url.includes("S".repeat(43)), c.url);
    assert.strictEqual(c.headers["X-Login-Secret"], "S".repeat(43));
  }
  assert.strictEqual(h.calls[h.calls.length - 1].method, "POST");
  assert.strictEqual(h.T.pending(), 0);
});

test("countdown text, the 30 s announcement once, expiry -> Start again", async () => {
  const h = harness((m, url) => (url.endsWith("/start") ? START : ok({ status: "pending", resend_in: 0 })));
  await h.flow.start("a@b.co");
  assert.strictEqual(kinds(h.ev, "tick")[0][1].text, "Expires in 2:00");
  assert.strictEqual(kinds(h.ev, "tick")[0][1].resendText, "Resend in 30 s");
  await h.T.advance(13000);
  assert.strictEqual(kinds(h.ev, "tick").pop()[1].text, "Expires in 1:47");
  await h.T.advance(80000);
  assert.deepStrictEqual(kinds(h.ev, "announce").filter((e) => e[1] === "30 seconds left").length, 1);
  await h.T.advance(30000);
  const out = kinds(h.ev, "outcome");
  assert.deepStrictEqual(out[out.length - 1].slice(1), ["expired", "The request expired. Start again."]);
  assert.strictEqual(h.T.pending(), 0);
});

for (const [status, msg] of [["denied", "The sign-in was refused on your phone."], ["superseded", "A newer sign-in request replaced this one."],
                             ["expired", "The request expired. Start again."]]) {
  test(`status ${status} ends the wait with a generic message`, async () => {
    const h = harness((m, url) => (url.endsWith("/start") ? START : ok({ status })));
    await h.flow.start("a@b.co");
    await h.T.advance(2000);
    assert.deepStrictEqual(kinds(h.ev, "outcome")[0].slice(1), [status, msg]);
    assert.strictEqual(h.T.pending(), 0);
  });
}

test("network errors back off 2, 4, 8, 10 s", async () => {
  const at = [];
  const h = harness((m, url, b, calls) => {
    if (url.endsWith("/start")) { return START; }
    at.push(h.T.now());
    return { status: 0, ok: false, data: null };
  });
  await h.flow.start("a@b.co");
  await h.T.advance(50000);
  const gaps = at.slice(1).map((t, i) => t - at[i]);
  assert.strictEqual(at[0], 2000);
  assert.deepStrictEqual(gaps.slice(0, 5), [2000, 4000, 8000, 10000, 10000]);
});

test("TOTP branch: totp_required shows the code step, the code completes; wrong code flashes", async () => {
  let n = 0;
  const h = harness((m, url, body) => {
    if (url.endsWith("/start")) { return START; }
    if (url.endsWith("/status")) { return ok({ status: "approved" }); }
    if (url.endsWith("/complete")) {
      n += 1;
      if (n === 1) { return ok({ totp_required: true, email_recovery: true, challenge: "CH" }); }
      if (body.code === "111111") { return bad(401, { error: "invalid credentials" }); }
      return ok({ account: {}, csrf_token: "x" });
    }
    if (url.endsWith("/email-recovery")) { return ok({ ok: true }); }
  });
  await h.flow.start("a@b.co");
  await h.T.advance(2000);
  assert.deepStrictEqual(kinds(h.ev, "totp")[0], ["totp", true]);
  await h.flow.submitCode("111 111", false);
  assert.ok(kinds(h.ev, "flash").some((e) => /Code not accepted/.test(e[1])));
  await h.flow.requestEmailRecovery();
  assert.deepStrictEqual(h.calls.find((c) => c.url.endsWith("/email-recovery")).body, { challenge: "CH" });
  assert.strictEqual(kinds(h.ev, "totpSent").length, 1);
  await h.flow.submitCode("ABCD-EFGH", true);
  const last = h.calls.filter((c) => c.url.endsWith("/complete")).pop();
  assert.deepStrictEqual(last.body, { recovery_code: "ABCD-EFGH" });
  assert.strictEqual(kinds(h.ev, "done").length, 1);
});

test("429 on start says how long to wait; 422 asks for a valid identifier; empty input does nothing", async () => {
  const h = harness((m, url) => bad(429, { error: "rate_limited" }, 120));
  await h.flow.start("a@b.co");
  assert.deepStrictEqual(kinds(h.ev, "flash")[0][1], "Too many attempts. Try again in 2 minutes, or use the Password tab.");
  const h2 = harness(() => bad(422, { error: "invalid_identifier" }));
  await h2.flow.start("12");
  assert.ok(/valid email address or mobile number/.test(kinds(h2.ev, "flash")[0][1]));
  const h3 = harness(() => START);
  await h3.flow.start("   ");
  assert.strictEqual(h3.calls.length, 0);
});

test("resend updates the cooldown; cancel stops polling and returns to the form", async () => {
  const h = harness((m, url) => {
    if (url.endsWith("/start")) { return START; }
    if (url.endsWith("/resend")) { return ok({ resend_in: 30 }); }
    if (url.endsWith("/cancel")) { return ok({ ok: true }); }
    return ok({ status: "pending" });
  });
  await h.flow.start("a@b.co");
  await h.T.advance(31000);
  await h.flow.resend();
  assert.ok(kinds(h.ev, "announce").some((e) => e[1] === "Sent again to your phone."));
  await h.T.advance(1000);
  assert.strictEqual(kinds(h.ev, "tick").pop()[1].resendText, "Resend in 29 s");
  await h.flow.cancel();
  assert.strictEqual(kinds(h.ev, "backToForm").length, 1);
  assert.strictEqual(h.T.pending(), 0);
  const before = h.calls.length;
  await h.T.advance(10000);
  assert.strictEqual(h.calls.length, before);
});

test("a 404 status (unknown or wrong secret) ends as expired", async () => {
  const h = harness((m, url) => (url.endsWith("/start") ? START : bad(404, { error: "not_found" })));
  await h.flow.start("a@b.co");
  await h.T.advance(2000);
  assert.strictEqual(kinds(h.ev, "outcome")[0][1], "expired");
});
