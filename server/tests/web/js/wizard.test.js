const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const W = require(path.join(__dirname, "../../../smsgw/web/static/wizard.js"));

const steps = [
  { ids: ["step-1", "fb-status-local"] },
  { ids: ["step-2", "done-totp"] },
  { ids: ["step-3"] },
  { ids: ["step-4", "lnk-providers"] },
  { ids: ["step-5", "alt-local", "alt-proxy", "alt-proxy-nginx", "alt-proxy-caddy", "alt-proxy-local", "alt-proxy-header", "alt-localhost"] }
];
const st = (kind, state) => ({ kind, state });

// ---- hash parsing ----
test("#step-N opens step N (1-based in the address, 0-based in code); out of range is ignored", () => {
  assert.deepStrictEqual(W.parseHash("#step-3", steps), { step: 2, target: null });
  assert.deepStrictEqual(W.parseHash("#step-1", steps), { step: 0, target: null });
  assert.deepStrictEqual(W.parseHash("#step-5", steps), { step: 4, target: null });
  ["#step-0", "#step-6", "#step-", "#step-x", "#step-2x", "#step--1", ""].forEach((h) => assert.deepStrictEqual(W.parseHash(h, steps), { step: null, target: null }, h));
});

test("legacy anchors inside a step open that step and name the element to scroll to", () => {
  assert.deepStrictEqual(W.parseHash("#alt-proxy", steps), { step: 4, target: "alt-proxy" });
  ["nginx", "caddy", "local", "header"].forEach((t) =>
    assert.deepStrictEqual(W.parseHash("#alt-proxy-" + t, steps), { step: 4, target: "alt-proxy-" + t }, t));
  assert.deepStrictEqual(W.parseHash("#alt-localhost", steps), { step: 4, target: "alt-localhost" });
  assert.deepStrictEqual(W.parseHash("#lnk-providers", steps), { step: 3, target: "lnk-providers" });
});

test("a hash that names nothing we know, or is not a string, selects nothing", () => {
  [undefined, null, 5, "#nope", "#alt-proxy-zzz", "step-2", "#"].forEach((h) => assert.deepStrictEqual(W.parseHash(h, steps), { step: null, target: null }, String(h)));
});

test("step ids never swallow each other: '#step-1' is not matched by prefix of '#step-10'", () => {
  assert.strictEqual(W.parseHash("#step-10", steps).step, null);
});

test("hashFor gives the address of a step", () => {
  assert.strictEqual(W.hashFor(0), "#step-1");
  assert.strictEqual(W.hashFor(4), "#step-5");
});

// ---- initial step ----
test("initial step: a step named in the address wins over everything", () => {
  const s = [st("required", "todo"), st("required", "todo")];
  assert.strictEqual(W.initialStep(s, 1), 1);
  assert.strictEqual(W.initialStep(s, 0), 0);
});

test("initial step: the first REQUIRED step that is not complete", () => {
  assert.strictEqual(W.initialStep([st("info", "complete"), st("required", "complete"), st("required", "todo"), st("required", "todo")], null), 2);
  assert.strictEqual(W.initialStep([st("optional", "todo"), st("required", "todo")], null), 1);   // required first, not merely first incomplete
});

test("initial step: nothing required to do -> step 1", () => {
  assert.strictEqual(W.initialStep([st("info", "complete"), st("info", "complete"), st("info", "complete"), st("optional", "todo"), st("optional", "todo")], null), 0);
  assert.strictEqual(W.initialStep([st("required", "complete"), st("required", "complete")], null), 0);
  assert.strictEqual(W.initialStep([], null), 0);
  assert.strictEqual(W.initialStep(null, null), 0);
});

test("initial step: unknown status entries are treated as not required", () => {
  assert.strictEqual(W.initialStep([null, {}, st("required", "todo")], null), 2);
});

// ---- bounds ----
test("next and back stay inside 0..n-1", () => {
  assert.strictEqual(W.move(0, 5, 1), 1);
  assert.strictEqual(W.move(4, 5, 1), 4);
  assert.strictEqual(W.move(0, 5, -1), 0);
  assert.strictEqual(W.move(3, 5, -1), 2);
  assert.strictEqual(W.move(2, 1, 1), 0);
});

test("jump clamps and rejects junk (the user can reach any step, never locked)", () => {
  assert.strictEqual(W.clamp(3, 5), 3);
  assert.strictEqual(W.clamp(-2, 5), 0);
  assert.strictEqual(W.clamp(9, 5), 4);
  assert.strictEqual(W.clamp("2", 5), 2);
  assert.strictEqual(W.clamp(NaN, 5), 0);
  assert.strictEqual(W.clamp(undefined, 5), 0);
});

test("pager state: Back disabled on the first step, Next on the last", () => {
  assert.deepStrictEqual(W.pager(0, 5), { backDisabled: true, nextDisabled: false });
  assert.deepStrictEqual(W.pager(2, 5), { backDisabled: false, nextDisabled: false });
  assert.deepStrictEqual(W.pager(4, 5), { backDisabled: false, nextDisabled: true });
  assert.deepStrictEqual(W.pager(0, 1), { backDisabled: true, nextDisabled: true });
});

test("compact label reads 'Step N of M'", () => {
  assert.strictEqual(W.compactText(1, 5), "Step 2 of 5");
  assert.strictEqual(W.compactText(0, 3), "Step 1 of 3");
});

// ---- keyboard ----
test("Left/Right move one step without wrapping; Home/End jump; other keys are not ours", () => {
  assert.strictEqual(W.keyTarget(2, 5, "ArrowRight"), 3);
  assert.strictEqual(W.keyTarget(2, 5, "ArrowLeft"), 1);
  assert.strictEqual(W.keyTarget(4, 5, "ArrowRight"), 4);
  assert.strictEqual(W.keyTarget(0, 5, "ArrowLeft"), 0);
  assert.strictEqual(W.keyTarget(2, 5, "Home"), 0);
  assert.strictEqual(W.keyTarget(2, 5, "End"), 4);
  ["Enter", "a", "Tab", "ArrowUp", " "].forEach((k) => assert.strictEqual(W.keyTarget(2, 5, k), null, k));
});

// ---- view model ----
test("view model: ordered steps, number, one aria-current=step, status icon and label from the SAME setup-status mapping", () => {
  const titles = ["Local", "2FA", "Signup", "Google", "Policy"];
  const sts = [st("info", "complete"), st("info", "complete"), st("info", "complete"), st("optional", "todo"), st("optional", "todo")];
  const v = W.stepViews(titles, 3, sts);
  assert.strictEqual(v.length, 5);
  assert.deepStrictEqual(v.map((x) => x.number), [1, 2, 3, 4, 5]);
  assert.deepStrictEqual(v.map((x) => x.ariaCurrent), [null, null, null, "step", null]);
  assert.deepStrictEqual(v.map((x) => x.selected), [false, false, false, true, false]);
  assert.deepStrictEqual(v.map((x) => x.panelHidden), [true, true, true, false, true]);
  assert.deepStrictEqual(v.map((x) => x.icon), ["circle-check", "circle-check", "circle-check", "circle-dashed", "circle-dashed"]);
  assert.deepStrictEqual(v.map((x) => x.cls), ["is-complete", "is-complete", "is-complete", "is-optional", "is-optional"]);
  assert.deepStrictEqual(v.map((x) => x.label), ["Complete", "Complete", "Complete", "Optional", "Optional"]);
  assert.strictEqual(v[3].title, "Google");
});

test("view model: required todo is a red cross; missing status degrades to unknown, never throws", () => {
  const v = W.stepViews(["a", "b"], 0, [st("required", "todo"), undefined]);
  assert.deepStrictEqual([v[0].icon, v[0].cls, v[0].label], ["circle-x", "is-todo", "Needs setup"]);
  assert.strictEqual(v[1].cls, "is-unknown");
});

test("view model: an out-of-range current step is clamped (exactly one step is current)", () => {
  const v = W.stepViews(["a", "b", "c"], 99, []);
  assert.deepStrictEqual(v.map((x) => x.selected), [false, false, true]);
});

// ---- ready / no-JS state ----
test("without JS the wizard is NOT ready: everything stays visible; only the JS layer flips it", () => {
  assert.deepStrictEqual(W.rootState(false), { ready: false, rootClass: "wizard", panelsHidden: false });
  assert.deepStrictEqual(W.rootState(true), { ready: true, rootClass: "wizard is-ready", panelsHidden: true });
});

test("only the current panel is visible once ready", () => {
  const v = W.stepViews(["a", "b", "c"], 1, []);
  assert.strictEqual(v.filter((x) => !x.panelHidden).length, 1);
});

// ---- status helpers ----
test("statusFor merges a setup-status item by id and leaves other steps alone", () => {
  const base = [st("info", "complete"), st("optional", "todo")];
  const out = W.applyItem(base, 1, { id: "authentication", kind: "optional", state: "complete" });
  assert.deepStrictEqual(out[1], { kind: "optional", state: "complete" });
  assert.deepStrictEqual(out[0], base[0]);
  assert.deepStrictEqual(base[1], st("optional", "todo"));    // input untouched
});

// ---- Task 31: where a deep link into a nested tab bar scrolls the page ----
test("scrollPlan: stepper to the top when stepper..tab bar fit one screen, else the tab bar to the top", () => {
  // viewport coordinates: navTop = top of the stepper, barBottom = bottom of the tab bar
  assert.deepStrictEqual(W.scrollPlan(100, 560, 800), { to: "stepper" });
  assert.deepStrictEqual(W.scrollPlan(-640, -43 + 41, 800), { to: "stepper" });           // everything above the viewport: bring the stepper back
  assert.deepStrictEqual(W.scrollPlan(-640, 300 + 41, 800), { to: "bar" });                // 981 px apart: too tall for one screen
  assert.deepStrictEqual(W.scrollPlan(0, 900, 800), { to: "bar" });                       // does not fit: the tab bar wins
  assert.deepStrictEqual(W.scrollPlan(-20, 770, 800), { to: "stepper" });                 // 790 <= 800 - 8 margin? 790 > 792? -> fits
  assert.deepStrictEqual(W.scrollPlan(NaN, 5, 800), { to: "bar" });                       // missing measurement: safe default
});
