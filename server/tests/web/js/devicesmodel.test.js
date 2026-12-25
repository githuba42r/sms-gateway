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

test("contacts sync labels name the device (unique per card) and the empty line is plain", () => {
  assert.strictEqual(D.syncLabel("Pixel 8"), "Sync contacts from Pixel 8");
  assert.strictEqual(D.forgetLabel("Pixel 8"), "Forget synced contacts from Pixel 8");
  assert.notStrictEqual(D.syncLabel("A"), D.syncLabel("B"));
  assert.strictEqual(D.contactsLine(""), "No contacts synced yet");
  assert.strictEqual(D.contactsLine("Last synced x · 3 contacts"), "Last synced x · 3 contacts");
  assert.match(D.noteClass("ok"), /\bok\b/);
  assert.match(D.noteClass("error"), /\bdanger\b/);
  assert.match(D.noteClass("waiting"), /\bmuted\b/);
  assert.match(D.noteClass(undefined), /\bmuted\b/);
});

// Task 74b: the number-conflict alert on the Devices page
test("alertsOf keeps only known alert kinds and tolerates missing data", () => {
  assert.deepStrictEqual(D.alertsOf({ alerts: [{ kind: "number_conflict", ts: 5 }, { kind: "bogus" }, null] }),
    [{ kind: "number_conflict", ts: 5 }]);
  assert.deepStrictEqual(D.alertsOf({}), []);
  assert.deepStrictEqual(D.alertsOf({ alerts: "x" }), []);
  assert.deepStrictEqual(D.alertsOf(undefined), []);
});

test("the number-conflict text says what to do and names nobody", () => {
  const t = D.alertText("number_conflict");
  assert.match(t, /^Someone tried to register this phone's number on another account on this server\./);
  assert.match(t, /remove this device from your account first\.$/);
  assert.strictEqual(D.alertText("constructor"), "");
  assert.strictEqual(D.alertText("other"), "");
});

test("dismissRequest deletes the one alert of the one device (ids escaped)", () => {
  assert.deepStrictEqual(D.dismissRequest("ab/c", "number_conflict"),
    { method: "DELETE", path: "/api/v1/devices/ab%2Fc/alerts/number_conflict" });
});
