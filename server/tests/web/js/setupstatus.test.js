const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const S = require(path.join(__dirname, "../../../smsgw/web/static/setupstatus.js"));

const item = (kind, state, extra) => Object.assign({ id: "push", title: "Push", kind, state, detail: "d", href: "/admin/fcm" }, extra);

test("required + complete is green with a tick", () => {
  const v = S.view(item("required", "complete"));
  assert.deepStrictEqual([v.cls, v.icon, v.label], ["is-complete", "✓", "Complete"]);
});

test("required + todo is red with a cross", () => {
  const v = S.view(item("required", "todo"));
  assert.deepStrictEqual([v.cls, v.icon, v.label], ["is-todo", "✗", "Needs setup"]);
});

test("optional + todo is blue with a different icon", () => {
  const v = S.view(item("optional", "todo"));
  assert.deepStrictEqual([v.cls, v.icon, v.label], ["is-optional", "◇", "Optional"]);
});

test("optional + complete is green with a tick, labelled optional", () => {
  const v = S.view(item("optional", "complete"));
  assert.deepStrictEqual([v.cls, v.icon, v.label], ["is-complete", "✓", "Complete (optional)"]);
});

test("the three icon shapes and the four labels are all distinct (never colour only)", () => {
  const vs = [["required", "complete"], ["required", "todo"], ["optional", "todo"], ["optional", "complete"]].map((p) => S.view(item(p[0], p[1])));
  assert.strictEqual(new Set(vs.map((v) => v.icon)).size, 3);
  assert.strictEqual(new Set(vs.map((v) => v.label)).size, 4);
  vs.forEach((v) => assert.ok(v.aria.includes(v.label)));
});

test("accessible name is the state label (the unused cardAria is gone)", () => {
  assert.strictEqual(S.view(item("required", "todo")).aria, "Needs setup");
  assert.strictEqual(S.view(item("required", "todo")).cardAria, undefined);
});

test("info items (admin, local sign-in) show as complete and never read optional or required", () => {
  const v = S.view(item("info", "complete"));
  assert.deepStrictEqual([v.cls, v.icon, v.label], ["is-complete", "✓", "Complete"]);
});

test("a visible label means the icon is hidden from assistive tech (no 'Complete Complete')", () => {
  assert.strictEqual(S.iconAria(S.view(item("required", "complete")), true).hidden, true);
  assert.strictEqual(S.iconAria(S.view(item("required", "complete")), true).label, null);
  assert.deepStrictEqual(S.iconAria(S.view(item("required", "complete")), false), { hidden: false, label: "Complete" });
});

test("unknown or malformed input degrades to a neutral, safe view", () => {
  [null, undefined, {}, { kind: "weird", state: "weird" }].forEach((x) => {
    const v = S.view(x);
    assert.strictEqual(v.cls, "is-unknown"); assert.strictEqual(v.label, "Unknown");
  });
});

test("byId indexes items and ignores junk", () => {
  const m = S.byId({ items: [item("required", "todo"), null, { nope: 1 }] });
  assert.deepStrictEqual(Object.keys(m), ["push"]);
  assert.deepStrictEqual(S.byId(null), {});
});

test("summary counts what is left to do (required only)", () => {
  const items = [item("required", "todo", { id: "a" }), item("required", "complete", { id: "b" }), item("optional", "todo", { id: "c" })];
  assert.deepStrictEqual(S.summary(items), { requiredTodo: 1, requiredTotal: 2, requiredDone: 1, text: "1 of 2 required steps complete" });
  assert.strictEqual(S.summary([item("required", "complete")]).text, "All required setup is complete");
});

test("cards are described with the item's own page link and plain-text fields only", () => {
  const c = S.card(item("required", "todo", { title: "<b>x</b>", detail: "needs <i>y</i>" }));
  assert.strictEqual(c.href, "/admin/fcm"); assert.strictEqual(c.title, "<b>x</b>");   // textContent will be used, never innerHTML
  assert.strictEqual(S.card(item("required", "todo", { href: "javascript:alert(1)" })).href, null);
  assert.strictEqual(S.card(item("required", "todo", { href: "//evil.example" })).href, null);
});

test("fresh server: informational items are excluded, '0 of 2 required steps complete'", () => {
  const items = [item("info", "complete", { id: "admin" }), item("required", "todo", { id: "push" }), item("required", "todo", { id: "email" }),
    item("optional", "todo", { id: "authentication" }), item("info", "complete", { id: "local-signin" })];
  const s = S.summary(items);
  assert.deepStrictEqual([s.requiredDone, s.requiredTotal, s.text], [0, 2, "0 of 2 required steps complete"]);
});
