const test = require("node:test");
const assert = require("node:assert");
const T = require("../../../smsgw/web/static/toastmodel.js");

function clock() {
  let now = 0, id = 0, q = [];
  return {
    setTimeout(f, ms) { q.push({ id: ++id, at: now + ms, f }); return id; },
    clearTimeout(i) { q = q.filter((t) => t.id !== i); },
    tick(ms) { const end = now + ms; for (;;) { q.sort((a, b) => a.at - b.at); const t = q[0]; if (!t || t.at > end) { break; } q.shift(); now = t.at; t.f(); } now = end; },
    pending() { return q.length; }
  };
}
function make(extra) {
  const c = clock(), log = [];
  const ctl = T.create(Object.assign({ setTimeout: c.setTimeout, clearTimeout: c.clearTimeout, reducedMotion: () => false,
    onFade: () => log.push("fade"), onGone: () => log.push("gone"), onRevive: () => log.push("revive") }, extra || {}));
  return { c, log, ctl };
}

test("defaults: 15 s on screen, 400 ms fade", () => {
  assert.strictEqual(T.DEFAULT_MS, 15000); assert.strictEqual(T.FADE_MS, 400);
  const { c, log, ctl } = make();
  ctl.start();
  c.tick(14999); assert.deepStrictEqual(log, []); assert.strictEqual(ctl.state(), "showing");
  c.tick(1); assert.deepStrictEqual(log, ["fade"]); assert.strictEqual(ctl.state(), "fading");
  c.tick(399); assert.deepStrictEqual(log, ["fade"]);
  c.tick(1); assert.deepStrictEqual(log, ["fade", "gone"]); assert.strictEqual(ctl.state(), "gone");
});

test("setDuration overrides the module default and 0 / junk restores it", () => {
  T.setDuration(50);
  try {
    const { c, log, ctl } = make(); ctl.start(); c.tick(49); assert.deepStrictEqual(log, []); c.tick(1); assert.deepStrictEqual(log, ["fade"]);
  } finally { T.setDuration(0); }
  assert.strictEqual(T.getDuration(), 15000);
});

test("hover pauses the timer; leaving restarts the full duration", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.start(); c.tick(900);
  ctl.hold("hover", true); c.tick(60000); assert.deepStrictEqual(log, []);
  ctl.hold("hover", false); c.tick(999); assert.deepStrictEqual(log, []); c.tick(1); assert.deepStrictEqual(log, ["fade"]);
});

test("hover and focus both hold; the timer restarts only when both are released", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.start(); ctl.hold("hover", true); ctl.hold("focus", true);
  ctl.hold("hover", false); c.tick(5000); assert.deepStrictEqual(log, []);
  ctl.hold("focus", false); c.tick(1000); assert.deepStrictEqual(log, ["fade"]);
});

test("a hold taken before start() delays the first timer", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.hold("hover", true); ctl.start(); c.tick(5000); assert.deepStrictEqual(log, []); assert.strictEqual(c.pending(), 0);
  ctl.hold("hover", false); c.tick(1000); assert.deepStrictEqual(log, ["fade"]);
});

test("hovering during the fade revives the message", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.start(); c.tick(1100); assert.strictEqual(ctl.state(), "fading");
  ctl.hold("hover", true); assert.strictEqual(ctl.state(), "showing"); assert.deepStrictEqual(log, ["fade", "revive"]);
  c.tick(10000); assert.strictEqual(ctl.state(), "showing");
  ctl.hold("hover", false); c.tick(1000); assert.strictEqual(ctl.state(), "fading");
});

test("dismiss removes at once, without a fade, and clears the timers", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.start(); c.tick(10); ctl.dismiss();
  assert.deepStrictEqual(log, ["gone"]); assert.strictEqual(c.pending(), 0);
  ctl.dismiss(); c.tick(5000); assert.deepStrictEqual(log, ["gone"]);   // idempotent
});

test("dismiss during the fade is gone once", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.start(); c.tick(1100); ctl.dismiss(); c.tick(5000); assert.deepStrictEqual(log, ["fade", "gone"]);
});

test("replace: cancel() stops the old controller silently, the new one runs its own clock", () => {
  const c = clock(), log = [];
  const mk = (n) => T.create({ setTimeout: c.setTimeout, clearTimeout: c.clearTimeout, reducedMotion: () => false, duration: 1000,
    onFade: () => log.push("fade" + n), onGone: () => log.push("gone" + n) });
  const a = mk(1); a.start(); c.tick(900);
  a.cancel(); const b = mk(2); b.start();
  c.tick(200); assert.deepStrictEqual(log, []);          // a's timer would have fired here
  c.tick(800); assert.deepStrictEqual(log, ["fade2"]);
  c.tick(400); assert.deepStrictEqual(log, ["fade2", "gone2"]);
});

test("reduced motion: no fade state, removed at once when the time is up", () => {
  const { c, log, ctl } = make({ duration: 1000, reducedMotion: () => true });
  ctl.start(); c.tick(1000); assert.deepStrictEqual(log, ["gone"]);
});

test("start twice does not double-arm; holds on a gone controller are ignored", () => {
  const { c, log, ctl } = make({ duration: 1000 });
  ctl.start(); ctl.start(); assert.strictEqual(c.pending(), 1);
  ctl.dismiss(); ctl.hold("hover", true); ctl.hold("hover", false); assert.strictEqual(c.pending(), 0); assert.deepStrictEqual(log, ["gone"]);
});
