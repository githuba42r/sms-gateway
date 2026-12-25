const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const fs = require("node:fs");
const STATIC = path.join(__dirname, "../../../smsgw/web/static");
const B = require(path.join(STATIC, "contactbookmodel.js"));
const C = require(path.join(STATIC, "contactsmodel.js"));

const N = (number, label = "mobile") => ({ number, label });
const K = (id, name, nums, extra = {}) => Object.assign({ id, name, numbers: nums.map((n) => (typeof n === "string" ? N(n) : n)), source: "phone", edited: false,
  device_id: "d1", notes: "", sync_state: "on_phone", sync_reason: null }, extra);
const BOOK = [K("1", "Anna Nguyen", ["+61412345671"]), K("2", "Bob Annabel", ["+61412345672"]), K("3", "Joanna Smith", ["+61293744000"]), K("4", "Émile Zola", ["+14155552671"])];

test("filter: word prefix first, then substring, then digits; empty query keeps everything in order", () => {
  assert.deepStrictEqual(B.filter(BOOK, "").map((c) => c.id), ["1", "2", "3", "4"]);
  assert.deepStrictEqual(B.filter(BOOK, "ann").map((c) => c.id), ["1", "2", "3"]);
  assert.deepStrictEqual(B.filter(BOOK, "anna ng").map((c) => c.id), ["1"]);
  assert.deepStrictEqual(B.filter(BOOK, "EMILE").map((c) => c.id), ["4"]);
  assert.deepStrictEqual(B.filter(BOOK, "9374").map((c) => c.id), ["3"]);
  assert.deepStrictEqual(B.filter(BOOK, "0293744000").map((c) => c.id), ["3"]);
  assert.deepStrictEqual(B.filter(BOOK, "zzz"), []);
});

test("visibleSlice and countText", () => {
  const s = B.visibleSlice(BOOK, 3);
  assert.strictEqual(s.rows.length, 3); assert.strictEqual(s.more, 1);
  assert.strictEqual(B.visibleSlice(BOOK, 10).more, 0);
  assert.strictEqual(B.countText(0, 0, ""), "No contacts.");
  assert.strictEqual(B.countText(4, 4, ""), "4 contacts.");
  assert.strictEqual(B.countText(1, 4, "x"), "1 contact matches.");
});

test("initials and avatar hue", () => {
  assert.strictEqual(B.initials("Anna Nguyen"), "AN");
  assert.strictEqual(B.initials("émile"), "É");
  assert.strictEqual(B.initials("  "), "#");
  assert.strictEqual(B.initials("+61 412"), "64");
  assert.strictEqual(B.initials("Mary Jane Watson"), "MJ");
  assert.ok(B.hue("Anna") >= 0 && B.hue("Anna") < 6); assert.strictEqual(B.hue("Anna"), B.hue("Anna"));
});

test("badges: phone / web only / edited", () => {
  assert.deepStrictEqual(B.badges(K("1", "A", ["+61412345671"])).map((b) => b.text), ["phone"]);
  assert.deepStrictEqual(B.badges(K("1", "A", ["+61412345671"], { edited: true })).map((b) => b.text), ["phone", "edited"]);
  assert.deepStrictEqual(B.badges(K("1", "A", ["+61412345671"], { source: "web", device_id: null, sync_state: "web_only" })).map((b) => b.text), ["web only"]);
  assert.deepStrictEqual(B.badges(K("1", "A", ["+61412345671"], { source: "web", sync_state: "pending" })), []);
});

test("syncInfo: nothing for a plain contact, icons for pending / confirmed / failed with the reason", () => {
  assert.strictEqual(B.syncInfo(BOOK[0]), null);
  assert.strictEqual(B.syncInfo(K("1", "A", ["+6141"], { source: "web", device_id: null, sync_state: "web_only" })), null);
  assert.strictEqual(B.syncInfo(K("1", "A", ["+6141"], { sync_state: "pending" })).icon, "circle-dashed");
  assert.strictEqual(B.syncInfo(K("1", "A", ["+6141"], { source: "web" })).icon, "circle-check");
  assert.strictEqual(B.syncInfo(K("1", "A", ["+6141"], { edited: true })).state, "on-phone");
  const f = B.syncInfo(K("1", "A", ["+6141"], { sync_state: "failed", sync_reason: "no_permission" }));
  assert.strictEqual(f.icon, "circle-x"); assert.strictEqual(f.text, "Allow contact editing in the app");
  assert.match(f.label, /Allow contact editing in the app/);
  assert.match(B.reasonText("zzz"), /could not apply/);
});

test("row labels are specific and links are encoded", () => {
  assert.strictEqual(B.rowLabel(BOOK[0]), "Anna Nguyen (+61 412 345 671)");
  assert.notStrictEqual(B.rowLabel(K("9", "Anna Nguyen", ["+61400000000"])), B.rowLabel(BOOK[0]));
  assert.strictEqual(B.rowLabel(K("9", "", ["+61400000000"])), "+61 400 000 000");
  assert.strictEqual(B.sendPath("+61412345678"), "/?to=%2B61412345678");
  assert.strictEqual(B.conversationPath("+61412345678"), "/conversation/%2B61412345678");
});

test("toParam accepts a valid number only", () => {
  assert.strictEqual(B.toParam("?to=%2B61412345678"), "+61412345678");
  assert.strictEqual(B.toParam("?x=1&to=0412%20345%20678"), "0412345678");
  assert.strictEqual(B.toParam("?to=abc"), null);
  assert.strictEqual(B.toParam("?to=%E0%A4%A"), null);
  assert.strictEqual(B.toParam(""), null);
  assert.strictEqual(B.toParam("?to=123"), null);
});

const DEVS = [{ id: "d1", name: "Pixel", status: "online", is_default: false }, { id: "d2", name: "Tab", status: "stale", is_default: true },
              { id: "d3", name: "Old", status: "revoked" }, { id: "d4", name: "Blocked", status: "blocked" }, { id: "d5", name: "Down", status: "unreachable" }];

test("device options: connected phones only; the default is preselected", () => {
  assert.deepStrictEqual(B.deviceOptions(DEVS).map((o) => o.id), ["d1", "d2", "d5"]);
  assert.strictEqual(B.emptyForm(DEVS).device_id, "d2");
  assert.strictEqual(B.emptyForm([]).device_id, null);
  assert.strictEqual(B.emptyForm([{ id: "x", name: "X", status: "online" }]).device_id, "x");
  const f = B.formFrom(BOOK[0], DEVS);
  assert.strictEqual(f.deviceLocked, true); assert.strictEqual(f.device_id, "d1"); assert.strictEqual(f.numbers[0].number, "+61412345671");
});

test("save note says where the contact goes", () => {
  assert.match(B.saveNote({ device_id: "d1" }), /saved to your phone the next time it is online/i);
  assert.match(B.saveNote({ device_id: null }), /gateway only/);
});

test("validate: required name, at least one number, typed numbers checked, body shape", () => {
  const f = B.emptyForm(DEVS);
  let v = B.validate(f);
  assert.strictEqual(v.ok, false); assert.ok(v.errors.name); assert.ok(v.errors.list); assert.strictEqual(v.body, null);
  f.name = "  Neil  "; f.numbers = [{ number: "0412 345 678", label: " mobile " }, { number: "", label: "" }];
  v = B.validate(f);
  assert.strictEqual(v.ok, true);
  assert.deepStrictEqual(v.body, { name: "Neil", numbers: [{ number: "0412 345 678", label: "mobile" }], notes: "", device_id: "d2" });
  f.numbers = [{ number: "abc", label: "" }];
  v = B.validate(f); assert.strictEqual(v.ok, false); assert.ok(v.errors.numbers[0]); assert.strictEqual(v.errors.list, "");
  f.numbers = [{ number: "123", label: "" }]; assert.strictEqual(B.validate(f).ok, false);
  f.numbers = [{ number: "0412345678", label: "x".repeat(41) }]; assert.strictEqual(B.validate(f).ok, false);
  f.name = "x".repeat(201); f.numbers = [{ number: "0412345678", label: "" }]; assert.ok(B.validate(f).errors.name);
  f.name = "n"; f.notes = "n".repeat(2001); assert.ok(B.validate(f).errors.notes);
  f.notes = ""; f.device_id = null; assert.strictEqual(B.validate(f).body.device_id, null);
});

test("validate: an edit never sends device_id (the phone cannot change)", () => {
  const v = B.validate(B.formFrom(BOOK[0], DEVS));
  assert.strictEqual(v.ok, true); assert.ok(!("device_id" in v.body));
});

test("server error texts", () => {
  assert.match(B.errorText({ status: 422, data: { error: "invalid_number" } }), /not a valid phone number/);
  assert.match(B.errorText({ status: 429, data: {} }), /Too many/);
  assert.match(B.errorText({ status: 422, data: { error: "device_not_available" } }), /not connected/);
  assert.match(B.errorText({ status: 500, data: null }), /error 500/);
});

test("duplicate warnings name the other contacts", () => {
  const t = B.warningText([{ code: "duplicate_number", number: "+61412345671", contact_ids: ["1", "zz"] }], { "1": BOOK[0] });
  assert.strictEqual(t, "+61 412 345 671 is also on Anna Nguyen, another contact.");
  assert.strictEqual(B.warningText([], {}), "");
});

test("delete copy: phone contacts say it is deleted from the phone; web-only ones say the phone is untouched", () => {
  const p = B.deleteCopy(BOOK[0]);
  assert.strictEqual(p.title, "Delete Anna Nguyen?");
  assert.strictEqual(p.text, "This also deletes the contact from your phone (it is removed from the phone's address book).");
  const w = B.deleteCopy(K("9", "Solo", ["+61412345678"], { source: "web", device_id: null, sync_state: "web_only" }));
  assert.strictEqual(w.text, "The contact is removed from the gateway. The phone's contact list is not changed.");
  assert.strictEqual(w.note, "");
  assert.strictEqual(B.onPhone(K("9", "P", ["+6141"], { source: "web", sync_state: "pending" })), true);
});

test("saved text and pending detection", () => {
  assert.match(B.savedText(K("1", "A", ["+6141"], { sync_state: "pending" }), true), /Contact added.*next time it is online/);
  assert.strictEqual(B.savedText(K("1", "A", ["+6141"], { sync_state: "web_only" }), false), "Contact saved.");
  assert.strictEqual(B.hasPending(BOOK), false);
  assert.strictEqual(B.hasPending([K("1", "A", ["+6141"], { sync_state: "pending" })]), true);
});

test("Task 64: drop hint, number choices (primary first) and file-drag detection", () => {
  const c = K("1", "Ann Lee", ["+61412345678", "+61455555555"]);
  c.numbers[1].label = "work";
  assert.strictEqual(B.dropHint(c), "Drop files to message Ann Lee");
  assert.strictEqual(B.dropHint(K("2", "", ["+61433333333"])), "Drop files to message " + C.formatNumber("+61433333333"));
  const ch = B.numberChoices(c);
  assert.strictEqual(ch.length, 2);
  assert.strictEqual(ch[0].value, "+61412345678");
  assert.strictEqual(ch[1].text, C.formatNumber("+61455555555") + " (work)");
  assert.deepStrictEqual(B.numberChoices({ numbers: [] }), []);
  assert.strictEqual(B.hasFiles(["text/plain", "Files"]), true);
  assert.strictEqual(B.hasFiles(["text/plain", "text/uri-list"]), false);
  assert.strictEqual(B.hasFiles(null), false);
});

test("the model never touches web storage or the network", () => {
  const src = fs.readFileSync(path.join(STATIC, "contactbookmodel.js"), "utf8");
  assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie|fetch\(|XMLHttpRequest/.test(src));
});
