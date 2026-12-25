const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const M = require(path.join(__dirname, "../../../smsgw/web/static/convmodel.js"));

// local-time constructors: the tests hold in any time zone
const at = (y, mo, d, h = 12, mi = 0, s = 0) => new Date(y, mo - 1, d, h, mi, s).getTime();
const NOW = at(2026, 12, 25, 15, 30);
const msg = (id, ts, o) => Object.assign({ id, direction: "in", address: "+61412345678", body: id, ts_ms: ts }, o);

test("time of day is zero-padded 24 h local time; the tooltip has weekday, date, year and seconds", () => {
  assert.strictEqual(M.timeOfDay(at(2026, 12, 25, 7, 5)), "07:05");
  assert.strictEqual(M.timeOfDay(at(2026, 12, 25, 23, 59)), "23:59");
  assert.strictEqual(M.fullStamp(at(2026, 12, 21, 14, 5, 9)), "Mon 21 Dec 2026, 14:05:09");
});

test("day headings: Today, Yesterday, then weekday + date (year only when not this year)", () => {
  assert.strictEqual(M.dayLabel(at(2026, 12, 25, 0, 1), NOW), "Today");
  assert.strictEqual(M.dayLabel(at(2026, 12, 24, 23, 59), NOW), "Yesterday");
  assert.strictEqual(M.dayLabel(at(2026, 12, 21), NOW), "Mon 21 Dec");
  assert.strictEqual(M.dayLabel(at(2025, 12, 21), NOW), "Sun 21 Dec 2025");
});

test("list time: clock today, Yesterday, weekday within a week, else the date", () => {
  assert.strictEqual(M.listTime(at(2026, 12, 25, 9, 7), NOW), "09:07");
  assert.strictEqual(M.listTime(at(2026, 12, 24, 9, 7), NOW), "Yesterday");
  assert.strictEqual(M.listTime(at(2026, 12, 22, 9, 7), NOW), "Tue");
  assert.strictEqual(M.listTime(at(2026, 12, 18, 9, 7), NOW), "18 Dec");
  assert.strictEqual(M.listTime(at(2025, 11, 2), NOW), "2 Nov 2025");
  assert.strictEqual(M.listTime(0, NOW), "");
});

test("groupByDay: one heading per local day, entries kept in order, a day boundary at local midnight", () => {
  const l = [msg("a", at(2026, 12, 23, 23, 59)), msg("b", at(2026, 12, 24, 0, 0)), msg("c", at(2026, 12, 24, 8)), msg("d", at(2026, 12, 25, 9))];
  const g = M.groupByDay(l, NOW);
  assert.deepStrictEqual(g.map((x) => [x.label, x.items.map((e) => e.id)]), [["Wed 23 Dec", ["a"]], ["Yesterday", ["b", "c"]], ["Today", ["d"]]]);
  assert.deepStrictEqual(M.groupByDay([], NOW), []);
});

test("merge: keyed by id (fresh copy wins), older pages stay, result sorted by (ts, id)", () => {
  const old = [msg("a", 1000), msg("j1", 3000, { job_id: "j1", direction: "out", state: "queued" })];
  const fresh = [msg("j1", 3000, { job_id: "j1", direction: "out", state: "sent" }), msg("b", 2000)];
  const m = M.merge(old, fresh);
  assert.deepStrictEqual(m.map((e) => e.id), ["a", "b", "j1"]);
  assert.strictEqual(m[2].state, "sent");
  assert.notStrictEqual(M.signature(old), M.signature(m));
  assert.strictEqual(M.signature(m), M.signature(M.merge(m, m)));
});

test("routes: /conversation/<encoded number> both ways; the list path has no number", () => {
  assert.strictEqual(M.pathFor("+61412345678"), "/conversation/%2B61412345678");
  assert.strictEqual(M.pathFor(""), "/conversations");
  assert.strictEqual(M.numberFromPath("/conversation/%2B61412345678"), "+61412345678");
  assert.strictEqual(M.numberFromPath("/conversation/ACME%20Bank"), "ACME Bank");
  assert.strictEqual(M.numberFromPath("/conversations"), "");
  assert.strictEqual(M.numberFromPath("/conversation/%E0%A4%A"), "");
  assert.strictEqual(M.numberFromPath("/"), "");
});

test("contact names: matched on the number's digits; sender ids and unknown numbers fall back to the number", () => {
  const find = M.nameIndex([{ name: "Ann Lee", numbers: [{ number: "+61412345678" }, { number: "+61400000001" }] },
                            { name: "", numbers: [{ number: "+61499999999" }] }, { name: "Bob", numbers: [{ number: "+14155550101" }] }]);
  assert.strictEqual(find("+61412345678"), "Ann Lee");
  assert.strictEqual(find("+61400000001"), "Ann Lee");
  assert.strictEqual(find("+14155550101"), "Bob");
  assert.strictEqual(find("+61499999999"), "");
  assert.strictEqual(find("ACME"), "");
  assert.strictEqual(find("12345"), "");
  assert.strictEqual(M.nameIndex(null)("+61412345678"), "");
});

test("conversation rows: name + number, count text, list time", () => {
  const find = M.nameIndex([{ name: "Ann Lee", numbers: [{ number: "+61412345678" }] }]);
  const rows = M.convRows([{ address: "+61412345678", last_ts_ms: at(2026, 12, 25, 9, 7), count: 3 },
                           { address: "+61411111111", last_ts_ms: at(2026, 12, 24, 9), count: 1 }], find, NOW);
  assert.deepStrictEqual([rows[0].title, rows[0].subtitle, rows[0].time, rows[0].countText, rows[0].path],
    ["Ann Lee", "+61412345678", "09:07", "3 messages", "/conversation/%2B61412345678"]);
  assert.deepStrictEqual([rows[1].title, rows[1].subtitle, rows[1].time, rows[1].countText], ["+61411111111", "", "Yesterday", "1 message"]);
  assert.match(rows[0].when, /^Fri 25 Dec 2026, 09:07:00$/);
});

// ---- Task 55: deleting a message ----
test("delete: request and copy say it is the gateway only", () => {
  assert.deepStrictEqual(M.deleteRequest("ab/c"), { method: "DELETE", path: "/api/v1/messages/ab%2Fc", body: { confirm: "delete" } });
  assert.ok(/removed from the gateway and this web app/.test(M.DELETE_COPY) && /copy on your phone is not deleted/.test(M.DELETE_COPY));
  assert.ok(/phone was not deleted/.test(M.DELETED_FLASH));
});

test("removeEntry returns a new list without the id, or the same list when absent", () => {
  const l = [msg("a", 1), msg("b", 2)];
  assert.deepStrictEqual(M.removeEntry(l, "a").map((e) => e.id), ["b"]);
  assert.strictEqual(M.removeEntry(l, "zzz"), l);
  assert.strictEqual(l.length, 2);
});

test("afterDelete: count down, last time follows the newest left, emptied conversation dropped, older history keeps it", () => {
  const convs = [{ address: "+1", last_ts_ms: 50, count: 2 }, { address: "+2", last_ts_ms: 40, count: 1 }];
  const left = [msg("a", 10)];
  assert.deepStrictEqual(M.afterDelete(convs, "+1", left, false)[0], { address: "+1", last_ts_ms: 10, count: 1 });
  assert.deepStrictEqual(M.afterDelete(convs, "+1", left, true)[0], { address: "+1", last_ts_ms: 50, count: 1 });
  assert.deepStrictEqual(M.afterDelete(convs, "+2", [], false).map((c) => c.address), ["+1"]);
  assert.strictEqual(M.afterDelete(convs, "+2", [], true).length, 2);
  assert.strictEqual(convs[0].count, 2);                      // input untouched
});
