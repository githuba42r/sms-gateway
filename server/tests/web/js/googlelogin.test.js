const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create } = require(path.join(__dirname, "../../../smsgw/web/static/googlelogin.js"));

function harness({ config, sdk, post } = {}) {
  const log = [];
  const api = (method, url, body) => {
    log.push([method, url]);
    if (method === "GET") { return Promise.resolve(config || { status: 200, ok: true, data: { enabled: true, config: { apiKey: "k", projectId: "p" } } }); }
    return Promise.resolve(post || { status: 200, ok: true, data: { account: { role: "user" } } });
  };
  const events = [];
  const stub = sdk || {
    init: (c) => { log.push(["sdk.init", c]); },
    signIn: () => { log.push(["sdk.signIn"]); return Promise.resolve("ID"); },
  };
  const g = create({ api, sdk: stub, ui: { flash: (m) => events.push(["flash", m]), done: (r) => events.push(["done", r]),
                                          busy: (b) => events.push(["busy", b]) } });
  return { g, log, events };
}

test("init fetches the config and initialises the SDK before any click", async () => {
  const h = harness();
  await h.g.init();
  assert.deepStrictEqual(h.log.map((x) => x[0]), ["GET", "sdk.init"]);
  assert.strictEqual(h.log[1][1].projectId, "p");
});

test("click calls signIn synchronously (inside the user gesture) and makes no network call first", async () => {
  const h = harness();
  await h.g.init();
  h.log.length = 0;
  const p = h.g.click();
  assert.deepStrictEqual(h.log, [["sdk.signIn"]], "signIn must have run before click() returned");
  await p;
  assert.deepStrictEqual(h.log.map((x) => x[0]), ["sdk.signIn", "POST"]);
  assert.deepStrictEqual(h.events.filter((e) => e[0] === "done").length, 1);
});

test("click before init finished explains and does not open a popup", async () => {
  const h = harness();
  const p = h.g.click();
  assert.ok(!h.log.some((x) => x[0] === "sdk.signIn"));
  await p;
  assert.match(h.events.find((e) => e[0] === "flash")[1], /still loading|not ready/i);
});

test("missing config shows a clear message", async () => {
  const h = harness({ config: { status: 200, ok: true, data: { enabled: false } } });
  await h.g.init();
  await h.g.click();
  assert.ok(!h.log.some((x) => x[0] === "sdk.signIn"));
  assert.match(h.events.find((e) => e[0] === "flash")[1], /not configured|not enabled/i);
});

test("missing SDK bundle shows a clear message", async () => {
  const h = harness({ sdk: null });
  const g2 = create({ api: () => Promise.resolve({ ok: true, data: { enabled: true, config: {} } }), sdk: undefined,
                      ui: { flash: (m) => h.events.push(["flash", m]), done() {}, busy() {} } });
  await g2.init();
  await g2.click();
  assert.match(h.events.find((e) => e[0] === "flash")[1], /not available|vendored|SDK/i);
});

for (const [code, re] of [["auth/popup-blocked", /blocked the .*popup/i], ["auth/popup-closed-by-user", /cancelled|closed/i],
                          ["auth/unauthorized-domain", /authori[sz]ed domain/i], ["auth/operation-not-allowed", /not enabled|Google provider/i],
                          ["auth/invalid-api-key", /API key.*(empty|malformed)/i], ["auth/api-key-not-valid", /rejected.*API key.*restricted/i],
                          ["auth/api-key-not-valid.please-pass-a-valid-api-key.", /rejected.*API key.*restricted/i],
                          ["auth/weird", /failed/i], ["auth/api-key-not-validxyz-other", /failed/i]]) {
  test("sdk error " + code + " maps to a clear message", async () => {
    const h = harness({ sdk: { init() {}, signIn: () => Promise.reject({ code }) } });
    await h.g.init();
    await h.g.click();
    assert.match(h.events.find((e) => e[0] === "flash")[1], re);
    assert.deepStrictEqual(h.events.filter((e) => e[0] === "busy").map((e) => e[1]), [true, false]);
  });
}

test("server answers map to messages", async () => {
  for (const [err, re] of [["pending_approval", /waiting for administrator/], ["signup_disabled", /signups are closed/],
                           ["setup_required", /not been set up/]]) {
    const h = harness({ post: { status: 403, ok: false, data: { error: err } } });
    await h.g.init();
    await h.g.click();
    assert.match(h.events.find((e) => e[0] === "flash")[1], re);
  }
});
