const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const G = require(path.join(__dirname, "../../../smsgw/web/static/composeguard.js"));

const dev = (id, status) => ({ id, status, name: id });

test("no devices: blocked, 'no phone is paired' wording", () => {
  const r = G.evaluate([], "");
  assert.strictEqual(r.state, "none");
  assert.strictEqual(r.canSend, false);
  assert.match(r.text, /pair a phone/i);
  assert.strictEqual(G.evaluate(undefined, "").state, "none");
});

test("only unconnected devices: blocked, 'wait for it to come online' wording", () => {
  for (const status of ["unreachable", "unregistered", "blocked", "revoked"]) {
    const r = G.evaluate([dev("a", status)], "a");
    assert.strictEqual(r.state, "unconnected", status);
    assert.strictEqual(r.canSend, false);
    assert.match(r.text, /come online/i);
  }
  assert.notStrictEqual(G.evaluate([], "").text, G.evaluate([dev("a", "unreachable")], "a").text);
});

test("online and stale (stored status active) both count as connected", () => {
  assert.strictEqual(G.evaluate([dev("a", "online")], "a").canSend, true);
  assert.strictEqual(G.evaluate([dev("a", "stale")], "a").canSend, true);
  assert.strictEqual(G.evaluate([dev("a", "online")], "a").text, "");
});

test("the CHOSEN device must be connected: a default that is unreachable is never rerouted", () => {
  const list = [dev("a", "unreachable"), dev("b", "online")];
  const r = G.evaluate(list, "a");
  assert.strictEqual(r.state, "selected_unconnected");
  assert.strictEqual(r.canSend, false);
  assert.strictEqual(G.evaluate(list, "b").canSend, true);
});

test("server refusals map to the same sentences", () => {
  assert.strictEqual(G.refusalText("no_connected_device"), G.OFFLINE_TEXT);
  assert.strictEqual(G.refusalText("device_not_connected"), G.SELECTED_TEXT);
  assert.strictEqual(G.refusalText("bad_number"), "");
});
