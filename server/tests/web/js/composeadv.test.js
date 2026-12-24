const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const A = require(path.join(__dirname, "../../../smsgw/web/static/composeadv.js"));

const sims = [{ subscription_id: 1, is_default: true }, { subscription_id: 2, is_default: false }];
const dev = (id, status, extra) => Object.assign({ id, status, name: "Phone " + id, sims, is_default: false, default_sim: null }, extra || {});

test("defaultDevice: the flagged default, else the first", () => {
  assert.strictEqual(A.defaultDevice([dev("a", "online"), dev("b", "online", { is_default: true })]).id, "b");
  assert.strictEqual(A.defaultDevice([dev("a", "online"), dev("b", "online")]).id, "a");
  assert.strictEqual(A.defaultDevice([]), null);
});

test("defaultSim: device default_sim, else the is_default SIM, else null (Phone default)", () => {
  assert.strictEqual(A.defaultSim(dev("a", "online", { default_sim: 2 })), 2);
  assert.strictEqual(A.defaultSim(dev("a", "online")), 1);
  assert.strictEqual(A.defaultSim(dev("a", "online", { sims: [] })), null);
  assert.strictEqual(A.defaultSim(null), null);
});

test("pickDevice: untouched keeps the default when connected, else the first connected one", () => {
  const list = [dev("a", "unreachable", { is_default: true }), dev("b", "online")];
  assert.strictEqual(A.pickDevice(list, "", false), "b");
  assert.strictEqual(A.pickDevice([dev("a", "online", { is_default: true }), dev("b", "online")], "b", false), "a");
  assert.strictEqual(A.pickDevice([dev("a", "unreachable", { is_default: true })], "", false), "a", "none connected: stay on the default");
  assert.strictEqual(A.pickDevice([], "", false), "");
});

test("pickDevice: a device the user chose is kept while it still exists", () => {
  const list = [dev("a", "online", { is_default: true }), dev("b", "unreachable")];
  assert.strictEqual(A.pickDevice(list, "b", true), "b");
  assert.strictEqual(A.pickDevice(list, "gone", true), "a");
});

test("hint: only when the default phone is not connected and another connected phone is used", () => {
  const list = [dev("a", "unreachable", { is_default: true }), dev("b", "online")];
  const h = A.hint(list, "b");
  assert.strictEqual(h.show, true);
  assert.strictEqual(h.text, "Sending from Phone b");
  assert.strictEqual(A.hint(list, "a").show, false, "selected is the default");
  const ok = [dev("a", "online", { is_default: true }), dev("b", "online")];
  assert.strictEqual(A.hint(ok, "b").show, false, "default is connected: nothing to explain");
  assert.strictEqual(A.hint([], "").show, false);
});

test("summary: hidden while the defaults are in use, 'Device: X · SIM: Y' once something changed", () => {
  const list = [dev("a", "online", { is_default: true }), dev("b", "online")];
  assert.deepStrictEqual(A.summary(list, "a", "1", "SIM 1"), { show: false, text: "" });
  const s = A.summary(list, "a", "2", "SIM 2");
  assert.strictEqual(s.show, true);
  assert.strictEqual(s.text, "Device: Phone a · SIM: SIM 2");
  assert.strictEqual(A.summary(list, "b", "1", "SIM 1").show, true, "other device");
  assert.strictEqual(A.summary(list, "a", "", "Phone default").text, "Device: Phone a · SIM: Phone default");
});

test("summary: the automatic switch to a connected phone is not a user change (the hint covers it)", () => {
  const list = [dev("a", "unreachable", { is_default: true }), dev("b", "online")];
  assert.strictEqual(A.summary(list, "b", "1", "SIM 1").show, false);
  assert.strictEqual(A.summary([], "", "", "").show, false);
});
