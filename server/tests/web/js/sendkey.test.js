const test = require("node:test");
const assert = require("node:assert");
const K = require("../../../smsgw/web/static/sendkey.js");

test("Ctrl+Enter and Cmd+Enter are the send chord", () => {
  assert.ok(K.isSendChord({ key: "Enter", ctrlKey: true }));
  assert.ok(K.isSendChord({ key: "Enter", metaKey: true }));
  assert.ok(K.isSendChord({ key: "Enter", ctrlKey: true, shiftKey: true }));
});
test("plain Enter, Shift+Enter and other keys are not", () => {
  assert.ok(!K.isSendChord({ key: "Enter" }));
  assert.ok(!K.isSendChord({ key: "Enter", shiftKey: true }));
  assert.ok(!K.isSendChord({ key: "a", ctrlKey: true }));
  assert.ok(!K.isSendChord({ key: "Tab", ctrlKey: true }));
  assert.ok(!K.isSendChord(null));
});
test("IME composition, Alt and key repeat are ignored", () => {
  assert.ok(!K.isSendChord({ key: "Enter", ctrlKey: true, isComposing: true }));
  assert.ok(!K.isSendChord({ key: "Enter", ctrlKey: true, keyCode: 229 }));
  assert.ok(!K.isSendChord({ key: "Enter", ctrlKey: true, altKey: true }));
  assert.ok(!K.isSendChord({ key: "Enter", ctrlKey: true, repeat: true }));
});
test("the hint names Ctrl, or Cmd on Apple platforms", () => {
  assert.strictEqual(K.hint("Linux x86_64"), "Send (Ctrl+Enter)");
  assert.strictEqual(K.hint("MacIntel"), "Send (Cmd+Enter)");
  assert.strictEqual(K.hint(undefined), "Send (Ctrl+Enter)");
});
