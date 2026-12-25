const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const F = require(path.join(__dirname, "../../../smsgw/web/static/mmsfit.js"));

// A fake canvas: the "JPEG" is w*h*q/ratio bytes; it records every attempt.
function fake(w, h, ratio, opts) {
  opts = opts || {};
  const calls = [];
  return {
    calls,
    decode: () => (opts.fail ? Promise.reject(new Error("x")) : Promise.resolve({ width: w, height: h, closed: false })),
    encode: (bmp, tw, th, q) => { calls.push([tw, th, q]); return Promise.resolve({ size: Math.round(tw * th * q / ratio), type: "image/jpeg" }); },
    pause: () => Promise.resolve(),
    release: (b) => { b.closed = true; },
  };
}

test("dimensions and ladder", () => {
  assert.deepStrictEqual(F.scaleDims(4000, 3000, 1600), { w: 1600, h: 1200 });
  assert.deepStrictEqual(F.scaleDims(300, 200, 1600), { w: 300, h: 200 });          // never upscaled
  assert.deepStrictEqual(F.ladder(4000, 3000).slice(0, 3), [{ w: 1600, h: 1200, q: 0.85 }, { w: 1600, h: 1200, q: 0.6 }, { w: 1280, h: 960, q: 0.85 }]);
  assert.strictEqual(F.ladder(4000, 3000).length, 10);
  assert.deepStrictEqual(F.ladder(900, 600).map((x) => x.w), [900, 900, 800, 800, 640, 640]);  // sizes >= source collapse
  assert.strictEqual(F.jpegName("IMG_1.PNG"), "IMG_1.jpg");
  assert.strictEqual(F.jpegName("photo"), "photo.jpg");
});

test("plan per kind", () => {
  assert.deepStrictEqual(F.plan({ type: "image/heic", size: 1 }, 1e6), { action: "refuse", code: "heic" });
  assert.deepStrictEqual(F.plan({ type: "application/pdf", size: 1 }, 1e6), { action: "refuse", code: "unsupported" });
  assert.deepStrictEqual(F.plan({ type: "image/png", size: 9e9 }, 1e6), { action: "encode" });
  assert.deepStrictEqual(F.plan({ type: "image/gif", size: 10 }, 100), { action: "asis" });
  assert.deepStrictEqual(F.plan({ type: "image/gif", size: 1000 }, 100), { action: "refuse", code: "gif_too_large", detail: 100 });
  assert.deepStrictEqual(F.plan({ type: "video/mp4", size: 1000 }, 100), { action: "refuse", code: "too_large", detail: 100 });
  assert.deepStrictEqual(F.plan({ type: "image/jpeg", size: 1 }, 0), { action: "refuse", code: "too_large", detail: 0 });
});

test("an image stops at the first attempt that fits, re-encoded as JPEG", async () => {
  const a = fake(4000, 3000, 10);          // 1600x1200@.85 = 163200, @.6 = 115200, 1280x960@.85 = 104448
  const r = await F.fit({ name: "x.png", type: "image/png", size: 5e6 }, 110000, a);
  assert.deepStrictEqual(a.calls, [[1600, 1200, 0.85], [1600, 1200, 0.6], [1280, 960, 0.85]]);
  assert.deepStrictEqual([r.type, r.name, r.size, r.width], ["image/jpeg", "x.jpg", 104448, 1280]);
  assert.strictEqual(r.bitmap.closed, false);                           // the caller still needs it for the thumbnail
});

test("a small JPEG is still re-encoded (metadata stripped)", async () => {
  const a = fake(640, 480, 10);
  const r = await F.fit({ name: "s.jpg", type: "image/jpeg", size: 2000 }, 1e9, a);
  assert.deepStrictEqual(a.calls, [[640, 480, 0.85]]);
  assert.strictEqual(r.type, "image/jpeg");
});

test("nothing fits: refused with the budget, bitmap released", async () => {
  const a = fake(4000, 3000, 1);
  await assert.rejects(F.fit({ name: "x.jpg", type: "image/jpeg", size: 1 }, 50, a), (e) => e.code === "too_large" && e.detail === 50);
  assert.strictEqual(a.calls.length, 10);
});

test("undecodable image and as-is files", async () => {
  await assert.rejects(F.fit({ name: "x.jpg", type: "image/jpeg", size: 9 }, 1e6, fake(1, 1, 1, { fail: true })), (e) => e.code === "decode");
  const file = { name: "v.mp4", type: "video/mp4", size: 900 };
  const r = await F.fit(file, 1000, fake(1, 1, 1));
  assert.strictEqual(r.blob, file);
  assert.strictEqual(r.type, "video/mp4");
  await assert.rejects(F.fit({ name: "a.gif", type: "image/gif", size: 2000 }, 1000, fake(1, 1, 1)), (e) => e.code === "gif_too_large");
});

test("thumbnail is <= 320 px and <= 64 KiB", async () => {
  const a = fake(4000, 3000, 1);
  const t = await F.thumbnail({ width: 4000, height: 3000 }, a);
  assert.deepStrictEqual(a.calls[0], [320, 240, 0.7]);
  assert.strictEqual(t.size, Math.round(320 * 240 * 0.7));
  const big = fake(4000, 3000, 0.1);
  assert.strictEqual(await F.thumbnail({ width: 4000, height: 3000 }, big), null);
});
