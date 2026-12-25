// Fitting files to the phone's MMS limit in the browser (spec §5 "Fitting the limit", D8). Pure planning + a canvas adapter;
// node-tested with a fake canvas (tests/web/js/mmsfit.test.js). No Worker: each encode attempt yields to the main thread first.
//   JPEG/PNG/WebP: always re-encoded as JPEG (that strips EXIF/GPS; there is no "send original"): longest side
//     1600 -> 1280 -> 1024 -> 800 -> 640 (never upscaled), quality 0.85 then 0.6 at each size, the first result within the
//     budget wins. Transparent PNG is flattened on white.
//   GIF: as-is when it fits (re-encoding would lose the animation), else refused.  HEIC: refused (only Safari can decode it).
//   Video/audio/vCard/text: as-is when it fits, else refused with the exact limit.
//   Thumbnail: a <= 320 px JPEG (<= 64 KiB) for images, uploaded with ?thumb_of=.
(function (root) {
  "use strict";

  var SIZES = [1600, 1280, 1024, 800, 640];
  var QUALITIES = [0.85, 0.6];
  var THUMB_PX = 320, THUMB_Q = 0.7, THUMB_MAX = 64 * 1024;
  var PREVIEW_PX = 96;

  function A() { return (typeof module !== "undefined" && module.exports) ? require("./attachmodel.js") : root.SGAttach; }

  // Target width/height for `longest` (never larger than the source).
  function scaleDims(w, h, longest) {
    var m = Math.max(w, h);
    if (!m || m <= longest) { return { w: w, h: h }; }
    var k = longest / m;
    return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
  }

  // The (longest side, quality) attempts for an image of w x h, in order; sizes at or above the source collapse into one.
  function ladder(w, h) {
    var out = [], seen = {};
    SIZES.forEach(function (s) {
      var d = scaleDims(w, h, s), k = d.w + "x" + d.h;
      if (seen[k]) { return; }
      seen[k] = true;
      QUALITIES.forEach(function (q) { out.push({ w: d.w, h: d.h, q: q }); });
    });
    return out;
  }

  function jpegName(name) {
    var n = String(name || "image");
    return /\.[a-z0-9]{1,5}$/i.test(n) ? n.replace(/\.[a-z0-9]{1,5}$/i, ".jpg") : n + ".jpg";
  }

  function refuse(code, detail) { var e = new Error(code); e.code = code; e.detail = detail; return e; }

  // What to do with a file before upload, given the bytes left: {action: "encode"|"asis"|"refuse", code?, detail?}.
  function plan(file, budget) {
    var kind = A().kindOf(file.type, file.name);
    if (kind === "heic") { return { action: "refuse", code: "heic" }; }
    if (kind === "unsupported") { return { action: "refuse", code: "unsupported" }; }
    if (budget <= 0) { return { action: "refuse", code: "too_large", detail: Math.max(0, budget) }; }
    if (kind === "image") { return { action: "encode" }; }
    if ((file.size || 0) <= budget) { return { action: "asis" }; }
    return { action: "refuse", code: kind === "gif" ? "gif_too_large" : "too_large", detail: budget };
  }

  // Fits one file. adapter: {decode(file) -> Promise<bitmap {width,height}>, encode(bitmap, w, h, q) -> Promise<Blob>,
  // pause() -> Promise (yield to the page), release(bitmap)}. Resolves {blob, type, name, size, width?, height?, bitmap?}
  // (the caller releases the bitmap after making the thumbnail/preview); rejects with err.code.
  function fit(file, budget, adapter) {
    var p = plan(file, budget);
    if (p.action === "refuse") { return Promise.reject(refuse(p.code, p.detail)); }
    if (p.action === "asis") {
      return Promise.resolve({ blob: file, type: A().normType(file.type, file.name), name: file.name, size: file.size });
    }
    return adapter.decode(file).then(function (bmp) {
      var tries = ladder(bmp.width, bmp.height), i = 0;
      function next() {
        if (i >= tries.length) {
          if (adapter.release) { adapter.release(bmp); }
          return Promise.reject(refuse("too_large", budget));
        }
        var t = tries[i++];
        return adapter.pause().then(function () { return adapter.encode(bmp, t.w, t.h, t.q); }).then(function (blob) {
          if (blob && blob.size <= budget) {
            return { blob: blob, type: "image/jpeg", name: jpegName(file.name), size: blob.size, width: t.w, height: t.h, bitmap: bmp };
          }
          return next();
        });
      }
      return next();
    }, function () { return Promise.reject(refuse("decode")); });
  }

  // A <= 320 px JPEG thumbnail of a decoded bitmap (null when it would exceed 64 KiB).
  function thumbnail(bmp, adapter) {
    var d = scaleDims(bmp.width, bmp.height, THUMB_PX);
    return adapter.encode(bmp, d.w, d.h, THUMB_Q).then(function (b) { return b && b.size <= THUMB_MAX ? b : null; });
  }

  // ---- the browser adapter (canvas). createImageBitmap honours EXIF orientation, then the pixels are redrawn on a white
  // canvas: no metadata survives. Previews are data: URLs (the page's CSP allows img-src data:, not blob:).
  function canvasAdapter(doc, win) {
    function canvas(w, h, bmp) {
      var c = doc.createElement("canvas");
      c.width = w; c.height = h;
      var g = c.getContext("2d");
      g.fillStyle = "#ffffff";
      g.fillRect(0, 0, w, h);
      g.imageSmoothingQuality = "high";
      g.drawImage(bmp, 0, 0, w, h);
      return c;
    }
    return {
      decode: function (file) {
        try { return win.createImageBitmap(file, { imageOrientation: "from-image" }); }
        catch (e) { return win.createImageBitmap(file); }
      },
      encode: function (bmp, w, h, q) {
        return new Promise(function (resolve) { canvas(w, h, bmp).toBlob(function (b) { resolve(b); }, "image/jpeg", q); });
      },
      preview: function (bmp) {
        var d = scaleDims(bmp.width, bmp.height, PREVIEW_PX);
        try { return canvas(d.w, d.h, bmp).toDataURL("image/jpeg", 0.7); } catch (e) { return null; }
      },
      pause: function () { return new Promise(function (r) { win.setTimeout(r, 0); }); },
      release: function (bmp) { if (bmp && bmp.close) { bmp.close(); } }
    };
  }

  var api = { SIZES: SIZES, QUALITIES: QUALITIES, THUMB_PX: THUMB_PX, THUMB_MAX: THUMB_MAX, scaleDims: scaleDims, ladder: ladder,
              plan: plan, fit: fit, thumbnail: thumbnail, jpegName: jpegName, canvasAdapter: canvasAdapter };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGFit = api; }
})(this);
