// The pairing panel goes away by itself after a successful pairing: it lingers 30 s, then fades for 400 ms and closes.
const test = require("node:test");
const assert = require("node:assert/strict");
const M = require("../../../smsgw/web/static/pairmodel.js");

test("success lingers 30 s, then fades for 400 ms before the panel closes", () => {
  assert.equal(M.SUCCESS_LINGER_MS, 30000);
  assert.equal(M.SUCCESS_FADE_MS, 400);
});
