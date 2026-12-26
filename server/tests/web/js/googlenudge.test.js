const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const N = require(path.join(__dirname, "../../../smsgw/web/static/googlenudge.js"));

function memory() {
  const m = {};
  return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); }, m: m };
}

test("armed by a local sign-in, asked on app pages only, until dismissed", () => {
  const raw = memory(), s = N.store(raw);
  assert.strictEqual(N.shouldAsk("home", s), false);            // not armed
  s.set("armed");
  assert.strictEqual(raw.m[N.KEY], "armed");
  assert.strictEqual(N.shouldAsk("home", s), true);
  assert.strictEqual(N.shouldAsk("admin-users", s), true);
  for (const p of ["login", "invite", "signup", "setup", "verify-email", "totp-recover", "google-link", "security", "admin-user-detail", "", null]) {
    assert.strictEqual(N.shouldAsk(p, s), false, String(p));
  }
  s.set("dismissed");
  assert.strictEqual(N.shouldAsk("home", s), false);
});

test("storage that is missing or throws: never shown, never an exception", () => {
  const throwing = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  for (const st of [null, undefined, throwing]) {
    const s = N.store(st);
    assert.doesNotThrow(() => s.set("armed"));
    assert.strictEqual(s.get(), null);
    assert.strictEqual(N.shouldAsk("home", s), false);
  }
});

test("shown only while Google sign-in is on and the account still has no link", () => {
  assert.strictEqual(N.shouldShow({ enabled: true, links: [] }), true);
  assert.strictEqual(N.shouldShow({ enabled: true, links: [{ id: "a" }] }), false);
  assert.strictEqual(N.shouldShow({ enabled: false, links: [] }), false);
  assert.strictEqual(N.shouldShow(null), false);
  assert.strictEqual(N.shouldShow({ enabled: true }), false);
});
