// Pictures for an MMS from the popup (roadmap E1): which files are accepted, how they are shrunk to the phone's carrier limit, the
// size/count summary, the message body (POST /api/v1/messages with `attachments`; the upload is client.uploadPicture) and the error
// sentences. DOM-free except canvasAdapter. The sizing is the web app's, copied (server/smsgw/web/static/mmsfit.js and
// attachmodel.js; tests/pictures.test.js runs both on the same inputs and expects the same answers):
//   JPEG/PNG/WebP: always re-encoded as JPEG (EXIF/GPS stripped), longest side 1600 -> 1280 -> 1024 -> 800 -> 640 (never
//   upscaled), quality 0.85 then 0.6 at each size, the first result within the budget wins; transparent PNG on white.
//   GIF: as-is when it fits (re-encoding would lose the animation), else refused. HEIC and every non-picture type: refused.
//   Budget: the SIM's carrier limit (sims[].mms_max_bytes, else 300 KiB) - UTF-8 text - 2 KiB overhead - the other pictures.
(function (root) {
  "use strict";

  var OVERHEAD = 2048;                 // estimated MMS headers + SMIL (the server and the phone use the same estimate)
  var MAX_ATTACHMENTS = 10;            // MMS_MAX_ATTACHMENTS default; the server answers too_many_attachments beyond it
  var FALLBACK_LIMIT = 300 * 1024;     // MMS_SEND_FALLBACK_LIMIT default: a SIM that reported no carrier limit
  var MAX_UPLOAD = 2 * 1024 * 1024;    // MMS_MAX_ATTACHMENT_BYTES default (one upload); the carrier limit is far below it
  var TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp"];    // the pictures of the server's MMS send allow-list
  var ACCEPT = TYPES.join(",");
  var ALIASES = { "image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg" };
  var EXT = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", gif: "image/gif", webp: "image/webp", heic: "image/heic", heif: "image/heif" };

  // ---- types (attachmodel.normType / kindOf, pictures only) ----
  function normType(type, name) {
    var t = String(type || "").split(";")[0].trim().toLowerCase();
    t = ALIASES[t] || t;
    if (!t || t === "application/octet-stream") {
      var m = /\.([a-z0-9]+)$/i.exec(String(name || ""));
      t = m ? (EXT[m[1].toLowerCase()] || t) : t;
    }
    return t;
  }
  // "image" (re-encoded to JPEG), "gif" (as-is), "heic" or "unsupported" (refused before anything is uploaded).
  function kindOf(type, name) {
    var t = normType(type, name);
    if (t === "image/heic" || t === "image/heif" || t === "image/avif") { return "heic"; }
    if (t === "image/jpeg" || t === "image/png" || t === "image/webp") { return "image"; }
    if (t === "image/gif") { return "gif"; }
    return "unsupported";
  }

  // ---- sizes (attachmodel.fmt / utf8Len / limitFor / canMms / used / budget) ----
  function fmt(n) {                     // 1024-based, like the server's limits: "412 KB", "1 MB", "1.2 MB"
    n = Math.max(0, n || 0);
    if (n < 1024) { return n + " B"; }
    if (n < 1024 * 1024) { return Math.round(n / 1024) + " KB"; }
    var mb = n / (1024 * 1024);
    return (Math.round(mb * 10) / 10).toString().replace(/\.0$/, "") + " MB";
  }
  function utf8Len(s) {
    s = String(s || "");
    var n = 0;
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i);
      if (c < 0x80) { n += 1; } else if (c < 0x800) { n += 2; }
      else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) { n += 4; i++; } else { n += 3; }
    }
    return n;
  }
  // The phone's limit for the chosen SIM: {bytes, known, simLabel}. device: an entry of GET /api/v1/devices (or null: not known
  // yet); sim: the picked subscription id as a string ("" = the phone's default SIM).
  function limitFor(device, sim) {
    var sims = (device && device.sims) || [];
    var sid = sim === "" || sim === null || sim === undefined ? (device ? device.default_sim : null) : parseInt(sim, 10);
    var s = sims.filter(function (x) { return x.subscription_id === sid; })[0] || (sims.length === 1 ? sims[0] : null);
    var label = s ? (s.label || "SIM " + s.subscription_id) : "SIM";
    if (s && s.mms_max_bytes) { return { bytes: s.mms_max_bytes, known: true, simLabel: label }; }
    return { bytes: FALLBACK_LIMIT, known: false, simLabel: label };
  }
  // The phone's "MMS sending (Beta)" toggle (the app then reports caps:["mms_send"]).
  function canMms(device) { return !!(device && (device.caps || []).indexOf("mms_send") >= 0); }
  function used(chips, text, subject, exceptKey) {
    var n = utf8Len(text) + utf8Len(subject) + OVERHEAD;
    (chips || []).forEach(function (c) { if (c.key !== exceptKey && c.state !== "error") { n += c.size || c.origSize || 0; } });
    return n;
  }
  function budget(limit, chips, text, subject, exceptKey) { return limit - used(chips, text, subject, exceptKey); }

  // ---- fitting (mmsfit.js) ----
  var SIZES = [1600, 1280, 1024, 800, 640];
  var QUALITIES = [0.85, 0.6];
  var PREVIEW_PX = 96;
  function scaleDims(w, h, longest) {
    var m = Math.max(w, h);
    if (!m || m <= longest) { return { w: w, h: h }; }
    var k = longest / m;
    return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
  }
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
  // {action: "encode"|"asis"|"refuse", code?, detail?} for one file and the bytes left.
  function plan(file, budgetLeft) {
    var kind = kindOf(file.type, file.name);
    if (kind === "heic") { return { action: "refuse", code: "heic" }; }
    if (kind === "unsupported") { return { action: "refuse", code: "unsupported" }; }
    if (budgetLeft <= 0) { return { action: "refuse", code: "too_large", detail: Math.max(0, budgetLeft) }; }
    if (kind === "image") { return { action: "encode" }; }
    if ((file.size || 0) <= budgetLeft) { return { action: "asis" }; }
    return { action: "refuse", code: kind === "gif" ? "gif_too_large" : "too_large", detail: budgetLeft };
  }
  // adapter: {decode(file) -> Promise<bitmap {width,height}>, encode(bitmap, w, h, q) -> Promise<Blob>, pause(), release(bitmap)}.
  // Resolves {blob, type, name, size, width?, height?, bitmap?} (the caller releases the bitmap); rejects with err.code.
  function fit(file, budgetLeft, adapter) {
    var p = plan(file, budgetLeft);
    if (p.action === "refuse") { return Promise.reject(refuse(p.code, p.detail)); }
    if (p.action === "asis") {
      return Promise.resolve({ blob: file, type: normType(file.type, file.name), name: file.name, size: file.size });
    }
    return adapter.decode(file).then(function (bmp) {
      var tries = ladder(bmp.width, bmp.height), i = 0;
      function next() {
        if (i >= tries.length) {
          if (adapter.release) { adapter.release(bmp); }
          return Promise.reject(refuse("too_large", budgetLeft));
        }
        var t = tries[i++];
        return adapter.pause().then(function () { return adapter.encode(bmp, t.w, t.h, t.q); }).then(function (blob) {
          if (blob && blob.size <= budgetLeft) {
            return { blob: blob, type: "image/jpeg", name: jpegName(file.name), size: blob.size, width: t.w, height: t.h, bitmap: bmp };
          }
          return next();
        });
      }
      return next();
    }, function () { return Promise.reject(refuse("decode")); });
  }
  // The canvas adapter (mmsfit.canvasAdapter): createImageBitmap honours EXIF orientation, the pixels are redrawn on a white
  // canvas, so no metadata survives. Previews are data: URLs.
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

  // ---- what the popup accepts ----
  // Picture files out of a paste / drop / clipboard read: a FileList, DataTransferItemList-like items, or an array. Non-files
  // (text, links) are left alone so a normal text paste still works.
  function filesOf(dt) {
    if (!dt) { return []; }
    var out = Array.prototype.slice.call(dt.files || []).filter(function (f) { return f && typeof f.size === "number"; });
    if (!out.length && dt.items) {
      Array.prototype.forEach.call(dt.items, function (it) {
        var f = it && it.kind === "file" && it.getAsFile ? it.getAsFile() : null;
        if (f) { out.push(f); }
      });
    }
    return out;
  }
  // A drag that carries files (the drop is only readable on drop; while dragging only the types are).
  function hasFiles(dt) {
    if (!dt) { return false; }
    if (dt.types && Array.prototype.indexOf.call(dt.types, "Files") >= 0) { return true; }
    return !!dt.items && Array.prototype.some.call(dt.items, function (it) { return it && it.kind === "file"; });
  }
  // The image type of a ClipboardItem's types (navigator.clipboard.read()), or "" when it holds no picture we can send.
  function clipboardType(types) {
    var list = Array.prototype.slice.call(types || []);
    for (var i = 0; i < TYPES.length; i++) { if (list.indexOf(TYPES[i]) >= 0) { return TYPES[i]; } }
    return list.filter(function (t) { return /^image\//.test(t); })[0] || "";
  }
  function pastedName(type, n) { return "pasted-picture" + (n > 1 ? "-" + n : "") + "." + ({ "image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp" }[type] || "png"); }
  // Which of `files` may be added next to `count` pictures: {accepted: [file], refused: [{name, code}]} in order. Codes:
  // heic | unsupported | too_many (beyond MAX_ATTACHMENTS).
  function checkAdd(count, files, max) {
    max = max || MAX_ATTACHMENTS;
    var out = { accepted: [], refused: [] }, n = count || 0;
    (files || []).forEach(function (f) {
      var k = kindOf(f && f.type, f && f.name);
      if (k === "heic" || k === "unsupported") { out.refused.push({ name: String((f && f.name) || "file"), code: k }); return; }
      if (n >= max) { out.refused.push({ name: String(f.name || "file"), code: "too_many" }); return; }
      n++; out.accepted.push(f);
    });
    return out;
  }

  // ---- the size/count summary under the thumbnails ----
  function summary(chips, text, lim) {
    var n = (chips || []).length;
    if (!n) { return { text: "", over: 0 }; }
    var u = used(chips, text, ""), over = Math.max(0, u - lim.bytes);
    var of = lim.known ? fmt(lim.bytes) + " (" + lim.simLabel + " carrier limit)" : fmt(lim.bytes) + ", carrier limit unknown";
    return { text: n + (n === 1 ? " picture, " : " pictures, ") + fmt(u) + " of " + of + (over ? ". Over the limit by " + fmt(over) : ""), over: over };
  }
  // null when the message may be sent now, else the reason. device: the chosen phone (null = not known: the server decides).
  function sendBlock(chips, text, lim, device) {
    chips = chips || [];
    if (!chips.length) { return null; }
    if (device && !canMms(device)) { return errorText("device_lacks_mms"); }
    if (chips.length > MAX_ATTACHMENTS) { return errorText("too_many"); }
    if (chips.some(function (c) { return c.state !== "ready"; })) { return "Wait until the pictures are ready."; }
    var s = summary(chips, text, lim);
    if (s.over) { return "Too large for MMS: over the limit by " + fmt(s.over) + " (" + fmt(lim.bytes) + " maximum). Remove a picture."; }
    return null;
  }

  // ---- the message request (docs/api.md "MMS"); the picture upload itself is client.uploadPicture ----
  // The POST /api/v1/messages body: text (may be empty with pictures) + attachments in order + the Advanced choices. No subject.
  function sendBody(to, text, ids, opts) {
    var b = Object.assign({ to: to, text: String(text || "") }, opts || {});
    if (ids && ids.length) { b.attachments = ids.slice(); }
    return b;
  }

  // ---- words: an error code (fitting, the upload or the send) -> a short sentence; null = not a picture problem ----
  var MSG_ENABLE = "This phone cannot send pictures yet. On the phone, open SMS Gateway, Settings, and turn on “MMS sending (Beta)”.";
  function errorText(code, detail) {
    switch (code) {
      case "device_lacks_mms": return MSG_ENABLE;
      case "mms_disabled": return "Picture messages are switched off on this server.";
      case "too_large": case "mms_too_large": case "payload_too_large":
        return "Too large for MMS" + (+detail ? " (max " + fmt(+detail) + ")" : "") + ". Remove a picture or send fewer.";
      case "gif_too_large": return "This GIF is too large for MMS" + (+detail ? " (max " + fmt(+detail) + ")" : "") + ".";
      case "too_many": case "too_many_attachments": return "Too many pictures: an MMS takes at most " + MAX_ATTACHMENTS + ".";
      case "heic": return "HEIC photos are not supported: convert to JPEG first.";
      case "unsupported": case "unsupported_type": case "type_mismatch": return "Only JPEG, PNG, GIF and WebP pictures can be sent.";
      case "decode": return "This picture could not be read.";
      case "unknown_attachment": return "A picture expired on the server. Press Send again.";
      case "quota_exceeded": return "Attachment storage on the server is full.";
      case "rate_limited": return "Too many pictures sent. Wait a minute and try again.";
      case "empty": return "This picture is empty.";
      default: return null;
    }
  }
  // What a failed navigator.clipboard.read() means for the user.
  function clipboardError(e) {
    var n = e && e.name;
    if (n === "NotAllowedError" || n === "SecurityError") { return "The browser did not allow reading the clipboard. Click in the message box and press Ctrl+V instead."; }
    if (n === "unsupported") { return "This browser cannot read pictures from the clipboard here. Click in the message box and press Ctrl+V instead."; }
    return "The clipboard could not be read. Click in the message box and press Ctrl+V instead.";
  }
  var NO_PICTURE = "There is no picture on the clipboard.";

  var api = { OVERHEAD: OVERHEAD, MAX_ATTACHMENTS: MAX_ATTACHMENTS, FALLBACK_LIMIT: FALLBACK_LIMIT, MAX_UPLOAD: MAX_UPLOAD, TYPES: TYPES,
              ACCEPT: ACCEPT, SIZES: SIZES, QUALITIES: QUALITIES, NO_PICTURE: NO_PICTURE, MSG_ENABLE: MSG_ENABLE,
              normType: normType, kindOf: kindOf, fmt: fmt, utf8Len: utf8Len, limitFor: limitFor, canMms: canMms, used: used, budget: budget,
              scaleDims: scaleDims, ladder: ladder, jpegName: jpegName, plan: plan, fit: fit, canvasAdapter: canvasAdapter,
              filesOf: filesOf, hasFiles: hasFiles, clipboardType: clipboardType, pastedName: pastedName, checkAdd: checkAdd, summary: summary, sendBlock: sendBlock,
              sendBody: sendBody, errorText: errorText, clipboardError: clipboardError };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGPictures = api; }
})(typeof self !== "undefined" ? self : this);
