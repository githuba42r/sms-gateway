const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const R = require(path.join(__dirname, "../../../smsgw/web/static/rowlabels.js"));

const fmt = (ts) => "T" + ts;
test("token revoke names are unique even for unlabelled tokens", () => {
  const a = { id: "1", label: "", scopes: ["send"], created_ts: 10, device_id: null };
  const b = { id: "2", label: "", scopes: ["send"], created_ts: 20, device_id: null };
  const c = { id: "3", label: "CI", scopes: ["read"], created_ts: 30, device_id: "d" };
  const names = [a, b, c].map((t) => R.tokenRevokeLabel(t, fmt, { d: "Pixel" }));
  assert.strictEqual(new Set(names).size, 3);
  assert.match(names[0], /unlabelled token/); assert.match(names[0], /T10/);
  assert.match(names[2], /CI/); assert.match(names[2], /Pixel/); assert.match(names[2], /T30/);
});

test("two unlabelled tokens made in the same second still get different names (short reference shown in the row)", () => {
  const a = { id: "aaaa111111", label: "", scopes: ["send"], created_ts: 10 }, b = { id: "bbbb222222", label: "", scopes: ["send"], created_ts: 10 };
  assert.notStrictEqual(R.tokenRevokeLabel(a, fmt, {}), R.tokenRevokeLabel(b, fmt, {}));
  assert.strictEqual(R.tokenShownLabel(a), "(no label, ref 111111)");
  assert.ok(R.tokenRevokeLabel(a, fmt, {}).includes("ref 111111"));
  assert.strictEqual(R.tokenShownLabel({ id: "x", label: "CI" }), "CI");
});

test("the token row shows the same words the button name uses", () => {
  assert.strictEqual(R.tokenShownLabel({ id: "abcdef", label: "" }), "(no label, ref abcdef)");
  assert.strictEqual(R.tokenShownLabel({ label: "CI" }), "CI");
});

