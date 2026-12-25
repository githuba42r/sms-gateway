"use strict";
const test = require("node:test");
const assert = require("node:assert");
const S = require("../src/sendmodel.js");

const book = [
  { name: "Joel Smith", numbers: [{ number: "+61412345678", label: "mobile" }] },
  { name: "Anna Joelsen", numbers: [{ number: "+61400111222" }] },
  { name: "Bob", numbers: [{ number: "+61498765432" }, { number: "+14155550100" }] },
];

test("suggest ranks name-word prefixes first, then inside the name, then number digits", () => {
  assert.deepStrictEqual(S.suggest(book, "joel").map((s) => s.name), ["Anna Joelsen", "Joel Smith"]);
  assert.deepStrictEqual(S.suggest(book, "oel s").map((s) => s.name), ["Joel Smith"]);
  assert.deepStrictEqual(S.suggest(book, "0412345").map((s) => s.number), ["+61412345678"]);
  assert.deepStrictEqual(S.suggest(book, "BOB").map((s) => s.number), ["+61498765432", "+14155550100"]);
});

test("suggest is empty for an empty or too-short digit query and respects the limit", () => {
  assert.deepStrictEqual(S.suggest(book, ""), []);
  assert.deepStrictEqual(S.suggest(book, "04"), []);
  assert.strictEqual(S.suggest(book, "6", 1).length, 0);
  assert.strictEqual(S.suggest(book, "+614", 2).length, 2);
});

const phoneA = { id: "a", name: "Pixel", status: "active", is_default: true, sims: [{ subscription_id: 1, number: "+61411", label: "SIM 1", is_default: true }, { subscription_id: 2, number: "+61422", label: "SIM 2" }] };
const phoneB = { id: "b", name: "Old", status: "active", sims: [{ subscription_id: 5, number: "+61433", label: "SIM 1", is_default: true }] };
const gone = { id: "c", name: "Gone", status: "unreachable", sims: [] };

test("deviceChoices lists only connected phones and offers the picker only when there are several", () => {
  const one = S.deviceChoices([phoneA, gone]);
  assert.strictEqual(one.showDevice, false);
  assert.strictEqual(one.defaultId, "a");
  const two = S.deviceChoices([phoneB, phoneA, gone]);
  assert.strictEqual(two.showDevice, true);
  assert.deepStrictEqual(two.devices.map((d) => d.id), ["b", "a"]);
  assert.strictEqual(two.defaultId, "a");
});

test("simChoices needs two SIMs and shows the number to send from", () => {
  assert.deepStrictEqual(S.simChoices(phoneB), []);
  const c = S.simChoices(phoneA);
  assert.deepStrictEqual(c.map((x) => x.value), ["", "1", "2"]);
  assert.strictEqual(c[0].label, "Default (+61411 (SIM 1))");
  assert.strictEqual(c[2].label, "+61422 (SIM 2)");
});

test("hasAdvanced is false for one phone with one SIM", () => {
  assert.strictEqual(S.hasAdvanced([phoneB]), false);
  assert.strictEqual(S.hasAdvanced([phoneA]), true);
  assert.strictEqual(S.hasAdvanced([phoneB, phoneA]), true);
});

test("sendOptions sends nothing for an untouched choice", () => {
  assert.deepStrictEqual(S.sendOptions({ deviceId: "", sim: "" }), {});
  assert.deepStrictEqual(S.sendOptions({ deviceId: "b", sim: "2" }), { device_id: "b", sim: 2 });
  assert.deepStrictEqual(S.sendOptions(null), {});
});
