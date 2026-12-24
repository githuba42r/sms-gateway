const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const fs = require("node:fs");
const STATIC = path.join(__dirname, "../../../smsgw/web/static");
const C = require(path.join(STATIC, "contactsmodel.js"));

const N = (number, label = "mobile") => ({ number, label });
const P = (id, name, ...nums) => ({ id, device_id: "d1", name, numbers: nums.map((n) => (typeof n === "string" ? N(n) : n)) });
const BOOK = [
  P("1", "Anna Nguyen", "+61412345671"), P("2", "Joanna Smith", "+61412345672"), P("3", "Bob Annabel", "+61412345673"),
  P("4", "Émile Zola", "+61412345674"), P("5", "Zoë Müller", "+61293744000", "+14155552671"), P("6", "Carol", "+14155552671"),
];
const names = (rows) => [...new Set(rows.map((r) => r.contact.name))];

test("fold removes accents and case", () => {
  assert.strictEqual(C.fold("  ÉMILE  Zoë "), "emile zoe");
  assert.strictEqual(C.fold("Straße"), "strasse");
});

test("ranking: name word-prefix, then name substring, then digits", () => {
  assert.deepStrictEqual(names(C.rank(BOOK, "ann")), ["Anna Nguyen", "Bob Annabel", "Joanna Smith"]);
  assert.deepStrictEqual(C.rank(BOOK, "ann").map((r) => r.score), [0, 0, 1]);
  assert.deepStrictEqual(names(C.rank(BOOK, "anna ng")), ["Anna Nguyen"]);
  assert.deepStrictEqual(names(C.rank(BOOK, "9374")), ["Zoë Müller"]);
  assert.strictEqual(C.rank(BOOK, "9374")[0].score, 2);
});

test("accent and case insensitive both ways", () => {
  assert.deepStrictEqual(names(C.rank(BOOK, "EMILE")), ["Émile Zola"]);
  assert.deepStrictEqual(names(C.rank(BOOK, "émile")), ["Émile Zola"]);
  assert.deepStrictEqual(names(C.rank(BOOK, "zoe muller")), ["Zoë Müller"]);
  assert.deepStrictEqual(names(C.rank(BOOK, "ZOË")), ["Zoë Müller"]);
});

test("digits: formatting ignored, national trunk 0 dropped, only matching numbers listed", () => {
  assert.deepStrictEqual(names(C.rank(BOOK, "(415) 555")), ["Zoë Müller", "Carol"].sort((a, b) => C.fold(a).localeCompare(C.fold(b))));
  const r = C.rank(BOOK, "04123456");
  assert.strictEqual(r.length, 4);
  assert.deepStrictEqual(C.rank(BOOK, "0293744000").map((x) => x.number), ["+61293744000"]);
  assert.deepStrictEqual(C.rank(BOOK, "415").map((x) => x.number), ["+14155552671", "+14155552671"]);
});

test("name match lists every number of the contact; digit match only the matching one", () => {
  assert.deepStrictEqual(C.rank(BOOK, "zoe").map((x) => x.number), ["+61293744000", "+14155552671"]);
  assert.deepStrictEqual(C.rank(BOOK, "2671").map((x) => x.contact.name).sort(), ["Carol", "Zoë Müller"]);
});

test("at most 8 suggestions; empty/1-digit queries give nothing", () => {
  const many = Array.from({ length: 30 }, (_, i) => P(String(i), "Person " + i, "+6141234" + String(5000 + i)));
  assert.strictEqual(C.rank(many, "person").length, 8);
  assert.strictEqual(C.rank(many, "person", 3).length, 3);
  assert.deepStrictEqual(C.rank(BOOK, ""), []);
  assert.deepStrictEqual(C.rank(BOOK, "   "), []);
  assert.deepStrictEqual(C.rank(BOOK, "7"), []);
});

test("contacts without numbers never appear", () => {
  assert.deepStrictEqual(C.rank([P("9", "Nobody")], "nobody"), []);
});

test("formatNumber", () => {
  assert.strictEqual(C.formatNumber("+61412345678"), "+61 412 345 678");
  assert.strictEqual(C.formatNumber("+14155552671"), "+1 415 555 2671");
  assert.strictEqual(C.formatNumber("+442071838750"), "+44 207 183 8750");
  assert.strictEqual(C.formatNumber("0412345678"), "0412345678");
});

test("typed number validation", () => {
  assert.deepStrictEqual(C.validateTyped("0412 345 678"), { ok: true, value: "0412345678" });
  assert.deepStrictEqual(C.validateTyped(" +61 (412) 345-678 "), { ok: true, value: "+61412345678" });
  assert.strictEqual(C.validateTyped("12345").reason, "short");
  assert.strictEqual(C.validateTyped("1234567890123456").reason, "long");
  assert.strictEqual(C.validateTyped("123456").ok, true);
  assert.strictEqual(C.validateTyped("123456789012345").ok, true);
  assert.strictEqual(C.validateTyped("04123abc78").reason, "chars");
  assert.strictEqual(C.validateTyped("Anna").reason, "chars");
  assert.strictEqual(C.validateTyped("+61+412345678").reason, "chars");
  assert.strictEqual(C.validateTyped("  ").reason, "empty");
  assert.ok(C.reasonText("short").length > 5);
});

test("splitTyped splits on comma, semicolon and newline", () => {
  assert.deepStrictEqual(C.splitTyped("0412345678, +61498765432;\n 0400000000,"), ["0412345678", "+61498765432", "0400000000"]);
});

test("chips: add, dedupe across forms, limit, remove, removeLast", () => {
  const c = C.createChips(3);
  assert.strictEqual(c.addSuggestion({ contact: BOOK[0], number: "+61412345671" }).ok, true);
  assert.deepStrictEqual(c.addTyped("0412345671"), { ok: false, reason: "duplicate" });
  assert.deepStrictEqual(c.addTyped("+61 412 345 671"), { ok: false, reason: "duplicate" });
  assert.strictEqual(c.addTyped("0498765432").ok, true);
  assert.strictEqual(c.addTyped("+61400000000").ok, true);
  assert.deepStrictEqual(c.addTyped("+61411111111"), { ok: false, reason: "limit" });
  assert.deepStrictEqual(c.values(), ["+61412345671", "0498765432", "+61400000000"]);
  assert.strictEqual(c.remove(1).value, "0498765432");
  assert.strictEqual(c.count(), 2);
  assert.strictEqual(c.removeLast().value, "+61400000000");
  assert.strictEqual(c.remove(7), null);
  assert.strictEqual(C.MAX_RECIPIENTS, 20);
});

test("short numbers are not merged by the suffix rule", () => {
  assert.strictEqual(C.sameNumber("123456", "0123456"), true);        // leading zeros only
  assert.strictEqual(C.sameNumber("1234567", "61234567"), false);       // < 8 digits: exact only
  assert.strictEqual(C.sameNumber("412345678", "+61412345678"), true);
});

test("chip labels", () => {
  assert.strictEqual(C.removeLabel({ name: "Anna Nguyen", display: "+61 412 345 678" }), "Remove Anna Nguyen +61 412 345 678");
  assert.strictEqual(C.removeLabel({ name: "", display: "0412345678" }), "Remove 0412345678");
});

// ---- store: lazy load, in memory ----
function pagesFetch(pages, log) {
  return (q) => {
    log.push(q);
    const m = /cursor=([^&]+)/.exec(q), i = m ? Number(decodeURIComponent(m[1])) : 0;
    if (q.indexOf("limit=1&") === -1 && q.endsWith("limit=1")) { return Promise.resolve({ ok: true, status: 200, data: { contacts: pages[0].contacts.slice(0, 1), synced: pages[0].synced, next_cursor: null } }); }
    return Promise.resolve({ ok: true, status: 200, data: pages[i] });
  };
}

test("store loads nothing until ensureLoaded, then every page once", async () => {
  const log = [];
  const pages = [
    { contacts: [P("1", "Anna", "+61412345671")], synced: { d1: { last_complete_ts: 10, count: 2 } }, next_cursor: "1" },
    { contacts: [P("2", "Bob", "+61412345672")], synced: { d1: { last_complete_ts: 10, count: 2 } }, next_cursor: null },
  ];
  const s = C.createStore({ fetchPage: pagesFetch(pages, log) });
  assert.strictEqual(log.length, 0);
  assert.strictEqual(s.state(), "idle");
  const p1 = s.ensureLoaded(), p2 = s.ensureLoaded();
  assert.strictEqual(p1, p2);
  await p1;
  await s.ensureLoaded();
  assert.strictEqual(log.length, 2);
  assert.strictEqual(s.state(), "ready");
  assert.strictEqual(s.count(), 2);
  assert.deepStrictEqual(names(s.search("bo")), ["Bob"]);
  assert.strictEqual(s.synced().d1.count, 2);
});

test("store: failed load is an error state and the next ensureLoaded retries", async () => {
  let fail = true, calls = 0;
  const s = C.createStore({ fetchPage: () => { calls++; return Promise.resolve(fail ? { ok: false, status: 500, data: null } : { ok: true, status: 200, data: { contacts: [P("1", "Anna", "+61412345671")], synced: {}, next_cursor: null } }); } });
  await s.ensureLoaded();
  assert.strictEqual(s.state(), "error");
  assert.strictEqual(s.count(), 0);
  fail = false;
  await s.ensureLoaded();
  assert.strictEqual(s.state(), "ready");
  assert.strictEqual(s.count(), 1);
  assert.strictEqual(calls, 2);
});

test("store: device names and forgetLocal", async () => {
  const s = C.createStore({ fetchPage: () => Promise.resolve({ ok: true, status: 200, data: { contacts: [P("1", "Anna", "+61412345671")], synced: { d1: { last_complete_ts: 5, count: 1 } }, next_cursor: null } }) });
  s.setDevices([{ id: "d1", name: "Pixel" }, { id: "d2", name: "Tablet" }]);
  assert.strictEqual(s.deviceCount(), 2);
  assert.strictEqual(s.deviceName("d2"), "Tablet");
  await s.ensureLoaded();
  let changes = 0;
  s.onChange(() => changes++);
  s.forgetLocal();
  assert.strictEqual(s.count(), 0);
  assert.deepStrictEqual(s.synced(), {});
  assert.strictEqual(changes, 1);
});

// ---- status text ----
test("status lines: empty hint, one device, several devices", () => {
  assert.deepStrictEqual(C.statusLines({}, {}), [C.EMPTY_HINT]);
  assert.ok(C.EMPTY_HINT.includes("Settings → Contacts"));
  assert.deepStrictEqual(C.statusLines({ d1: { last_complete_ts: null, count: 0 } }, {}), [C.EMPTY_HINT]);
  const one = C.statusLines({ d1: { last_complete_ts: 1800000000, count: 3 } }, { d1: "Pixel" });
  assert.match(one[0], /^Last synced .+ · 3 contacts$/);
  const two = C.statusLines({ d1: { last_complete_ts: 1800000000, count: 1 }, d2: { last_complete_ts: 1800000000, count: 2 } }, { d1: "Pixel", d2: "Tablet" });
  assert.match(two[0], /^Pixel: Last synced .+ 1 contact$/);
  assert.match(two[1], /^Tablet: /);
});

test("sync answers: 202 / 409 / 503 / 429 each have a clear message", () => {
  assert.strictEqual(C.syncAnswer(202, "Pixel").kind, "waiting");
  for (const s of [409, 503, 429, 404, 500]) {
    const a = C.syncAnswer(s, "Pixel");
    assert.strictEqual(a.kind, "error");
    assert.ok(a.text.length > 20);
  }
  assert.match(C.syncAnswer(409, "Pixel").text, /Pixel/);
  assert.match(C.syncAnswer(503, "Pixel").text, /administrator/);
  assert.match(C.syncAnswer(429, "Pixel").text, /Too many/);
});

// ---- polling (fake clock) ----
function fakeTimers() {
  let t = 0, id = 0; const q = new Map();
  return {
    timers: { setTimeout: (fn, ms) => { q.set(++id, { at: t + ms, fn }); return id; }, clearTimeout: (h) => q.delete(h), now: () => t },
    async advance(ms) {
      const end = t + ms;
      for (;;) {
        const next = [...q.entries()].sort((a, b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > end) break;
        q.delete(next[0]); t = next[1].at; next[1].fn();
        await new Promise((r) => setImmediate(r));
      }
      t = end;
    },
    pending: () => q.size,
  };
}

test("poller checks every 5 s and stops when the sync finished", async () => {
  const f = fakeTimers(); let checks = 0, done = 0, timeout = 0;
  const p = C.createPoller({ timers: f.timers, check: () => Promise.resolve(++checks === 3), onDone: () => done++, onTimeout: () => timeout++ });
  p.start();
  await f.advance(4999); assert.strictEqual(checks, 0);
  await f.advance(1); assert.strictEqual(checks, 1);
  await f.advance(10000); assert.strictEqual(checks, 3);
  assert.deepStrictEqual([done, timeout], [1, 0]);
  assert.strictEqual(p.active(), false);
  assert.strictEqual(f.pending(), 0);
  await f.advance(60000); assert.strictEqual(checks, 3);
});

test("poller gives up after 60 s", async () => {
  const f = fakeTimers(); let checks = 0, done = 0, timeout = 0;
  const p = C.createPoller({ timers: f.timers, check: () => { checks++; return Promise.resolve(false); }, onDone: () => done++, onTimeout: () => timeout++ });
  p.start();
  await f.advance(120000);
  assert.strictEqual(checks, 12);
  assert.deepStrictEqual([done, timeout], [0, 1]);
  assert.strictEqual(f.pending(), 0);
});

test("poller survives a failing check and stop() cancels", async () => {
  const f = fakeTimers(); let checks = 0, timeout = 0;
  const p = C.createPoller({ timers: f.timers, check: () => { checks++; return Promise.reject(new Error("net")); }, onDone: () => {}, onTimeout: () => timeout++ });
  p.start();
  await f.advance(30000);
  assert.strictEqual(checks, 6);
  p.stop();
  await f.advance(60000);
  assert.strictEqual(checks, 6);
  assert.strictEqual(timeout, 0);
});

test("syncFinished compares last_complete_ts with the baseline", () => {
  assert.strictEqual(C.syncFinished({ d1: { last_complete_ts: 100 } }, "d1", 100), false);
  assert.strictEqual(C.syncFinished({ d1: { last_complete_ts: 101 } }, "d1", 100), true);
  assert.strictEqual(C.syncFinished({ d1: { last_complete_ts: 5 } }, "d1", 0), true);
  assert.strictEqual(C.syncFinished({}, "d1", 0), false);
  assert.strictEqual(C.syncFinished({ d1: { last_complete_ts: null } }, "d1", 0), false);
});

// ---- privacy: no web storage in the contacts code ----
test("contacts code never touches web storage, cookies or IndexedDB", () => {
  for (const f of ["contactsmodel.js", "contactspanel.js", "recipientfield.js"]) {
    const src = fs.readFileSync(path.join(STATIC, f), "utf8").split("\n").filter((l) => !/^\s*\/\//.test(l)).join("\n");
    assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie|caches\.|serviceWorker/i.test(src), f);
  }
});

test("the default timers are wrapped (a bare window.setTimeout called as timers.setTimeout throws Illegal invocation in browsers)", () => {
  const src = fs.readFileSync(path.join(STATIC, "contactsmodel.js"), "utf8");
  assert.ok(!/setTimeout:\s*setTimeout/.test(src));
  assert.ok(/setTimeout:\s*function\s*\(fn, ms\)/.test(src));
});

test("poller checkNow (live contacts.synced) checks at once and finishes without waiting for the tick", async () => {
  const f = fakeTimers(); let checks = 0, done = 0;
  let finished = false;
  const p = C.createPoller({ timers: f.timers, check: () => { checks++; return Promise.resolve(finished); }, onDone: () => done++, onTimeout: () => {} });
  p.checkNow();                                   // not started: ignored
  assert.strictEqual(checks, 0);
  p.start();
  await f.advance(1000);
  finished = true;
  p.checkNow();
  await new Promise((r) => setImmediate(r));
  assert.deepStrictEqual([checks, done], [1, 1]);
  assert.strictEqual(f.pending(), 0, "the 5 s tick was cancelled");
});

test("poller checkNow during a running check runs exactly one more check after it", async () => {
  const f = fakeTimers(); let checks = 0, release;
  const p = C.createPoller({ timers: f.timers, check: () => { checks++; return checks === 1 ? new Promise((r) => { release = r; }) : Promise.resolve(true); },
                             onDone: () => {}, onTimeout: () => {} });
  p.start();
  await f.advance(5000);
  assert.strictEqual(checks, 1);
  p.checkNow(); p.checkNow();
  assert.strictEqual(checks, 1, "no overlapping checks");
  release(false);
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(checks, 2);
  assert.strictEqual(p.active(), false);
});
