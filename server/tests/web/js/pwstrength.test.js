const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const M = require(path.join(__dirname, "../../../smsgw/web/static/pwstrength.js"));

test("empty and short passwords are not ok", () => {
  assert.deepStrictEqual([M.strength("").ok, M.strength("").level], [false, 0]);
  assert.strictEqual(M.strength("aB3$xY9").ok, false);
  assert.strictEqual(M.strength("aB3$xY9").level, 1);
  assert.match(M.strength("abc").label, /at least 8/);
  assert.strictEqual(M.strength("12345678").ok, true);
});
test("the stand-in estimate has three levels", () => {
  assert.strictEqual(M.strength("password1234").level, 1);
  assert.strictEqual(M.strength("aaaaaaaaaaaa").level, 1);
  assert.strictEqual(M.strength("Xk29-qLwzz").level, 2);
  assert.strictEqual(M.strength("correct Horse battery Staple 42!").level, 3);
  assert.deepStrictEqual([1, 2, 3].map((l) => ["", "Weak", "Medium", "Strong"][l]), ["Weak", "Medium", "Strong"]);
});
test("zxcvbn scores map to weak, medium and strong, with its hint for the weak and medium ones", () => {
  const fake = (score, warning) => () => ({ score, feedback: { warning, suggestions: ["Add another word"] } });
  assert.deepStrictEqual([0, 1, 2, 3, 4].map((s) => M.strength("whatever long", fake(s, "")).level), [1, 1, 2, 3, 3]);
  assert.strictEqual(M.strength("whatever long", fake(1, "This is a very common password")).hint, "This is a very common password");
  assert.strictEqual(M.strength("whatever long", fake(2, "")).hint, "Add another word");
  assert.strictEqual(M.strength("whatever long", fake(4, "x")).hint, "");
  assert.strictEqual(M.strength("short", fake(4, "")).ok, false);          // the length rule still applies
});
