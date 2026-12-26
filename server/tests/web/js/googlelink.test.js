// The security page's "Link a Google account" (googlelink.js) reuses googlelogin.js with another endpoint and messages.
const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create } = require(path.join(__dirname, "../../../smsgw/web/static/googlelogin.js"));

test("endpoint and serverMessage options: the same popup flow posts the ID token to the link route", async () => {
  const log = [], events = [];
  const api = (method, url, body) => {
    log.push([method, url, body]);
    if (method === "GET") { return Promise.resolve({ status: 200, ok: true, data: { enabled: true, config: { apiKey: "k", projectId: "p" } } }); }
    return Promise.resolve({ status: 409, ok: false, data: { error: "google_already_linked" } });
  };
  const g = create({ api, endpoint: "/api/v1/account/google", serverMessage: (code) => "M:" + code,
                     sdk: { init() {}, signIn: () => Promise.resolve("ID") },
                     ui: { flash: (m) => events.push(m), done() {}, busy() {} } });
  await g.init();
  await g.click();
  assert.deepStrictEqual(log[1], ["POST", "/api/v1/account/google", { id_token: "ID" }]);
  assert.deepStrictEqual(events, ["M:google_already_linked"]);
});

test("without the options the sign-in endpoint and messages are unchanged", async () => {
  const log = [], events = [];
  const api = (method, url) => {
    log.push([method, url]);
    if (method === "GET") { return Promise.resolve({ status: 200, ok: true, data: { enabled: true, config: { apiKey: "k", projectId: "p" } } }); }
    return Promise.resolve({ status: 409, ok: false, data: { error: "google_already_linked" } });
  };
  const g = create({ api, sdk: { init() {}, signIn: () => Promise.resolve("ID") }, ui: { flash: (m) => events.push(m), done() {}, busy() {} } });
  await g.init();
  await g.click();
  assert.strictEqual(log[1][1], "/api/v1/auth/login/firebase");
  assert.match(events[0], /already belongs to an account/);
});
