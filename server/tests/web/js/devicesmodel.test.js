const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const D = require(path.join(__dirname, "../../../smsgw/web/static/devicesmodel.js"));
const L = require(path.join(__dirname, "../../../smsgw/web/static/fcmlogic.js"));

test("removeRequest always carries the confirm word and escapes the id", () => {
  assert.deepStrictEqual(D.removeRequest("ab/c"), { method: "DELETE", path: "/api/v1/devices/ab%2Fc", body: { confirm: "remove" } });
});

test("done text says whether the phone was notified", () => {
  assert.strictEqual(D.removeDoneText({ ok: true, phone_notified: true }), "Device removed. The phone was notified.");
  for (const reason of ["fcm_unconfigured", "push_failed", "not_pushable", undefined]) {
    assert.strictEqual(D.removeDoneText({ ok: true, phone_notified: false, reason }),
      "Device removed, but the phone could not be notified (it will reset itself the next time it connects).");
  }
  assert.strictEqual(D.removeDoneText(undefined),
    "Device removed, but the phone could not be notified (it will reset itself the next time it connects).");
});

test("the reason hint is plain language and never raw codes", () => {
  assert.match(D.reasonHint("fcm_unconfigured"), /push notifications are not set up/i);
  assert.match(D.reasonHint("push_failed"), /could not be delivered/i);
  assert.match(D.reasonHint("not_pushable"), /no usable push address/i);
  assert.strictEqual(D.reasonHint("weird"), "");
});

test("copy names the device and warns about what is deleted", () => {
  const c = D.removeCopy("Pixel 8");
  assert.strictEqual(c.title, "Remove Pixel 8?");
  assert.match(c.consequence, /messages/i);
  assert.match(c.consequence, /contacts/i);
});

test("the shared confirm machine gates the removal: tick, confirm, Cancel and Escape abort", () => {
  let s = L.confirmInitial();
  s = L.confirmStep(s, { type: "open" });
  assert.strictEqual(L.confirmStep(s, { type: "confirm" }).fire, false);       // unticked: nothing fires
  s = L.confirmStep(s, { type: "tick", value: true });
  assert.strictEqual(L.canConfirm(s), true);
  assert.strictEqual(L.confirmStep(s, { type: "escape" }).open, false);
  assert.strictEqual(L.confirmStep(s, { type: "confirm" }).fire, true);
});
