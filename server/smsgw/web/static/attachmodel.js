// DOM-free model of the MMS compose box (tests/web/js/attachmodel.test.js; docs/superpowers/specs/2026-12-25-mms-design.md §5):
// the chip state machine, the budget arithmetic against the phone's carrier limit and every user-facing sentence. mms.js draws it.
// A chip: {key, name, type, origSize, size, state, progress, id, error, preview, kind}. States:
//   fitting (shrinking in the browser) -> uploading (progress 0..1) -> ready (staged on the server, id set) | error (error.code).
(function (root) {
  "use strict";

  var OVERHEAD = 2048;                 // estimated MMS headers + SMIL (the server and the phone use the same estimate)
  var MAX_ATTACHMENTS = 10;            // MMS_MAX_ATTACHMENTS default; the server answers too_many_attachments beyond it
  var FALLBACK_LIMIT = 300 * 1024;     // MMS_SEND_FALLBACK_LIMIT default: a SIM that reported no carrier limit
  var MAX_SUBJECT = 40;
  // what the Attach picker offers (<input accept>); the server's allow-list decides
  var ACCEPT = "image/*,video/*,audio/*,.vcf";
  var SEND_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp", "video/mp4", "video/3gpp", "audio/mpeg", "audio/mp4",
    "audio/aac", "audio/amr", "text/vcard", "text/plain"];
  var ALIASES = { "image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg", "audio/mp3": "audio/mpeg", "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4", "text/x-vcard": "text/vcard", "video/3gp": "video/3gpp", "audio/x-aac": "audio/aac" };
  var EXT = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", gif: "image/gif", webp: "image/webp", mp4: "video/mp4",
    m4v: "video/mp4", "3gp": "video/3gpp", mp3: "audio/mpeg", m4a: "audio/mp4", aac: "audio/aac", amr: "audio/amr",
    vcf: "text/vcard", txt: "text/plain", heic: "image/heic", heif: "image/heif" };

  function normType(type, name) {
    var t = String(type || "").split(";")[0].trim().toLowerCase();
    t = ALIASES[t] || t;
    if (!t || t === "application/octet-stream") {
      var m = /\.([a-z0-9]+)$/i.exec(String(name || ""));
      t = m ? (EXT[m[1].toLowerCase()] || t) : t;
    }
    return t;
  }

  // How a file is fitted: "image" (re-encoded to JPEG: shrunk, EXIF stripped), "gif" (as-is: re-encoding loses animation),
  // "asis" (video/audio/vCard/text: no transcoding), "heic" or "unsupported" (refused before upload).
  function kindOf(type, name) {
    var t = normType(type, name);
    if (t === "image/heic" || t === "image/heif" || t === "image/avif") { return "heic"; }
    if (t === "image/jpeg" || t === "image/png" || t === "image/webp") { return "image"; }
    if (t === "image/gif") { return "gif"; }
    return SEND_TYPES.indexOf(t) >= 0 ? "asis" : "unsupported";
  }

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

  // The phone's limit for the chosen SIM: {bytes, known, simLabel}. device: an entry of GET /api/v1/devices; sim: the picked
  // subscription id as a string ("" = the phone's default SIM).
  function limitFor(device, sim) {
    var sims = (device && device.sims) || [];
    var sid = sim === "" || sim === null || sim === undefined ? (device ? device.default_sim : null) : parseInt(sim, 10);
    var s = sims.filter(function (x) { return x.subscription_id === sid; })[0] || (sims.length === 1 ? sims[0] : null);
    var label = s ? (s.label || "SIM " + s.subscription_id) : "SIM";
    if (s && s.mms_max_bytes) { return { bytes: s.mms_max_bytes, known: true, simLabel: label }; }
    return { bytes: FALLBACK_LIMIT, known: false, simLabel: label };
  }

  // MMS send needs the phone's "MMS sending (Beta)" toggle (the app then reports caps:["mms_send"]); always Beta in the MVP.
  function canMms(device) { return !!(device && (device.caps || []).indexOf("mms_send") >= 0); }
  var BETA = true;

  function used(chips, text, subject, exceptKey) {
    var n = utf8Len(text) + utf8Len(subject) + OVERHEAD;
    (chips || []).forEach(function (c) { if (c.key !== exceptKey && c.state !== "error") { n += c.size || c.origSize || 0; } });
    return n;
  }
  // Bytes left for one more file (or for chip `exceptKey` being fitted): limit - text - overhead - the other files.
  function budget(limit, chips, text, subject, exceptKey) { return limit - used(chips, text, subject, exceptKey); }

  // The meter under the chips.
  function meter(chips, text, subject, lim) {
    var u = used(chips, text, subject), over = u - lim.bytes;
    var of = lim.known ? fmt(lim.bytes) + " (" + lim.simLabel + " carrier limit)" : fmt(lim.bytes) + ", carrier limit unknown";
    return { used: u, limit: lim.bytes, over: over > 0 ? over : 0, text: fmt(u) + " of " + of,
             overText: over > 0 ? "Over the limit by " + fmt(over) : "" };
  }

  // What the aria-live region says after files were added/removed: "3 files attached, 1.2 MB, over the limit by 200 KB".
  function announcement(chips, text, subject, lim) {
    var live = (chips || []).filter(function (c) { return c.state !== "error"; });
    if (!chips || !chips.length) { return "No files attached"; }
    var m = meter(chips, text, subject, lim);
    var s = live.length + (live.length === 1 ? " file" : " files") + " attached, " + fmt(m.used);
    if (m.over) { s += ", over the limit by " + fmt(m.over); }
    var bad = chips.length - live.length;
    if (bad) { s += "; " + bad + (bad === 1 ? " file has" : " files have") + " a problem"; }
    return s;
  }

  // ---- the chip state machine (returns a new list; never mutates) ----
  var seq = 0;
  function newChip(file) {
    var t = normType(file.type, file.name);
    seq += 1;
    return { key: "c" + seq + "-" + Date.now().toString(36), name: String(file.name || "file"), type: t, origSize: file.size || 0,
             size: 0, state: "fitting", progress: 0, id: null, thumbId: null, error: null, preview: null, kind: kindOf(t, file.name) };
  }
  function patch(chips, key, f) {
    return chips.map(function (c) { return c.key === key ? Object.assign({}, c, f(c)) : c; });
  }
  function reduce(chips, a) {
    chips = chips || [];
    switch (a.type) {
      case "add": return chips.concat([a.chip]);
      case "fitted": return patch(chips, a.key, function (c) {
        return { state: "uploading", size: a.size, type: a.mime || c.type, name: a.name || c.name, preview: a.preview || null, progress: 0 };
      });
      case "progress": return patch(chips, a.key, function (c) { return c.state === "uploading" ? { progress: Math.max(0, Math.min(1, a.value)) } : {}; });
      case "uploaded": return patch(chips, a.key, function () { return { state: "ready", id: a.id, progress: 1, error: null }; });
      case "thumb": return patch(chips, a.key, function () { return { thumbId: a.id }; });
      case "failed": return patch(chips, a.key, function () { return { state: "error", error: { code: a.code, detail: a.detail || "" } }; });
      case "retry": return patch(chips, a.key, function () { return { state: "fitting", error: null, progress: 0 }; });
      case "remove": return chips.filter(function (c) { return c.key !== a.key; });
      case "clear": return [];
      default: return chips;
    }
  }
  function find(chips, key) { return (chips || []).filter(function (c) { return c.key === key; })[0] || null; }

  // Send is allowed when every chip is ready, nothing is over the limit, the count is within MAX_ATTACHMENTS and (without files)
  // there is text. {ok, reason}.
  function sendState(chips, text, subject, lim, device) {
    chips = chips || [];
    if (!chips.length) { return { ok: String(text || "").trim() !== "", mms: false, reason: "" }; }
    if (!canMms(device)) { return { ok: false, mms: true, reason: "This phone cannot send MMS yet: turn on “MMS sending (Beta)” in the app on the phone." }; }
    if (chips.length > MAX_ATTACHMENTS) { return { ok: false, mms: true, reason: "Too many files: an MMS takes at most " + MAX_ATTACHMENTS + "." }; }
    if (chips.some(function (c) { return c.state === "error"; })) { return { ok: false, mms: true, reason: "Remove or retry the files marked with a problem." }; }
    if (chips.some(function (c) { return c.state !== "ready"; })) { return { ok: false, mms: true, reason: "Wait until every file is uploaded." }; }
    var m = meter(chips, text, subject, lim);
    if (m.over) { return { ok: false, mms: true, reason: "Too large for MMS: over the limit by " + fmt(m.over) + " (" + fmt(lim.bytes) + " maximum)." }; }
    if (utf8Len(subject) && String(subject).length > MAX_SUBJECT) { return { ok: false, mms: true, reason: "The subject is longer than " + MAX_SUBJECT + " characters." }; }
    return { ok: true, mms: true, reason: "" };
  }
  function sendLabel(chips) { return chips && chips.length ? "Send MMS" : "Send message"; }
  function readyIds(chips) { return (chips || []).filter(function (c) { return c.state === "ready" && c.id; }).map(function (c) { return c.id; }); }

  // ---- words ----
  // An error code of a chip (from mmsfit.js or the server) -> a sentence. Colour is never the only signal: the chip shows it.
  function errorText(err, lim) {
    var code = err && err.code, d = err && err.detail;
    if (code === "too_large" || code === "mms_too_large" || code === "payload_too_large") {
      return "Too large for MMS" + (d ? " (max " + fmt(+d || 0) + ")" : lim ? " (max " + fmt(lim.bytes) + ")" : "");
    }
    if (code === "gif_too_large") { return "GIF too large for MMS (max " + fmt(+d || 0) + ")"; }
    if (code === "heic") { return "HEIC photos are not supported: convert to JPEG first"; }
    if (code === "unsupported" || code === "unsupported_type" || code === "type_mismatch") { return "Unsupported file type"; }
    if (code === "decode") { return "This image could not be read"; }
    if (code === "quota_exceeded") { return "Attachment storage is full"; }
    if (code === "network") { return "Upload failed: network problem"; }
    if (code === "mms_disabled") { return "MMS is switched off on this server"; }
    if (code === "rate_limited") { return "Too many uploads: wait a minute"; }
    return "Upload failed" + (code ? " (" + String(code) + ")" : "");
  }
  function retryable(err) {
    if (!err) { return false; }
    return ["network", "rate_limited", "upload_failed"].indexOf(err.code) >= 0 || /^http_5/.test(err.code || "");
  }

  // A refused POST /api/v1/messages with attachments -> a sentence (null: not an MMS refusal).
  function sendErrorText(code, detail) {
    switch (code) {
      case "device_lacks_mms": return "This phone cannot send MMS yet: turn on “MMS sending (Beta)” in the app on the phone.";
      case "mms_too_large": return "Too large for the phone's carrier (max " + fmt(+detail || 0) + "). Remove a file or send fewer.";
      case "too_many_attachments": return "Too many files for one MMS.";
      case "unknown_attachment": return "A file is no longer available (it expired or was removed). Attach it again.";
      case "mms_disabled": return "MMS is switched off on this server.";
      case "bad_subject": return "The subject is too long (at most 40 characters).";
      case "quota_exceeded": return "Attachment storage is full.";
      default: return null;
    }
  }

  // MMS failure reasons the phone reports (spec §2.2) -> plain language for the bubble's status line.
  var REASONS = {
    mms_error_data_disabled: "Mobile data is off on the phone: MMS needs mobile data",
    mms_error_no_data_network: "No mobile data network on the phone: MMS needs mobile data",
    mms_error_invalid_apn: "The phone's MMS settings (APN) are wrong",
    mms_error_unable_connect_mms: "The phone could not reach the carrier's MMS service",
    mms_error_http_failure: "The carrier's MMS service refused the message",
    mms_error_io_error: "The phone could not send the MMS (I/O error)",
    mms_error_retry: "The carrier asked to try again later",
    mms_error_configuration_error: "The phone's MMS configuration is incomplete",
    mms_error_invalid_subscription_id: "The chosen SIM is not available",
    mms_error_inactive_subscription: "The chosen SIM is not active",
    mms_error_mms_disabled_by_carrier: "The carrier has switched MMS off for this SIM",
    mms_too_large: "Too large for the carrier",
    attachment_download_failed: "The phone could not download the attachment",
    interrupted_before_send: "Interrupted on the phone before sending: send it again",
    device_lacks_mms: "The phone cannot send MMS (Beta toggle off)",
    // reported by the Android app (docs/test-vectors-mms.json contract.report.failed_reasons)
    mms_disabled: "MMS sending (Beta) is switched off on the phone",
    mms_unsupported: "The app on the phone cannot send MMS: update it",
    encode_failed: "The phone could not build the MMS",
    too_many_attachments: "Too many files for one MMS",
    invalid_job: "The phone refused the message as invalid",
    mms_error_unspecified: "The phone could not send the MMS (unspecified error)"
  };
  function reasonText(r) {
    if (REASONS[r]) { return REASONS[r]; }
    var m = /^mms_rejected_(\d+)$/.exec(String(r || ""));
    return m ? "The carrier rejected the MMS (status " + m[1] + ")" : "";
  }

  // ---- received / sent attachments in a bubble ----
  function isImage(t) { return /^image\/(jpeg|png|gif|webp)$/.test(t || ""); }
  function isVideo(t) { return /^video\/(mp4|3gpp)$/.test(t || ""); }
  function isAudio(t) { return /^audio\/(mpeg|mp4|aac|amr)$/.test(t || ""); }
  function src(a, thumb) { return "/api/v1/attachments/" + encodeURIComponent(a.id) + (thumb ? "?thumb=1" : ""); }
  // What a bubble shows for one attachment: {kind: image|video|audio|card|file|pending|missing, label, src, thumb, alt}.
  function display(a, who) {
    if (a.state === "pending") { return { kind: "pending", label: "Arriving from phone…" }; }
    if (a.state === "missing") { return { kind: "missing", label: "Not available (removed on the phone)" }; }
    var name = a.name || "";
    if (isImage(a.content_type)) {
      return { kind: "image", src: src(a), thumb: a.has_thumb ? src(a, true) : src(a),
               alt: "Image from " + (who || "this conversation") + ", " + fmt(a.size), label: name || "Image" };
    }
    if (isVideo(a.content_type)) { return { kind: "video", src: src(a), label: (name || "Video") + ", " + fmt(a.size) }; }
    if (isAudio(a.content_type)) { return { kind: "audio", src: src(a), label: (name || "Audio") + ", " + fmt(a.size) }; }
    if (a.content_type === "text/vcard") { return { kind: "card", src: src(a), label: "Contact card" + (name ? ": " + name : ""), size: fmt(a.size) }; }
    return { kind: "file", src: src(a), label: name || "Attachment", size: fmt(a.size), type: a.content_type };
  }
  // Images of a thread, in order, for the lightbox: [{id, src, alt}].
  function gallery(entries) {
    var out = [];
    (entries || []).forEach(function (e) {
      (e.attachments || []).forEach(function (a) {
        if (a.state === "ready" && isImage(a.content_type)) { out.push({ id: a.id, src: src(a), name: a.name || "" }); }
      });
    });
    return out;
  }
  // Who an attachment is "from" in its alt text: the contact name, else the masked number; "you" for what this account sent.
  function sender(e, lookup) {
    if (e.direction === "out") { return "you"; }
    var a = String(e.address || ""), n = lookup ? lookup(a) : "";
    if (n) { return n; }
    var d = a.replace(/\D/g, "");
    return /^\+?[0-9 ]{6,}$/.test(a) ? (a.charAt(0) === "+" ? "+" : "") + new Array(Math.max(1, d.length - 2)).join("*") + d.slice(-3) : a;
  }

  // "Group · 3 people": the sender plus the other participants (names where the contacts are synced).
  function groupLine(e, lookup) {
    var p = e.participants || [];
    if (!p.length) { return ""; }
    var names = p.map(function (n) { return (lookup && lookup(n)) || n; });
    return "Group · " + (p.length + 1) + " people: " + names.join(", ");
  }

  // Drag and drop (Task 65). `dt` is a plain description of a DataTransfer: { types: [...], items: [{kind}], files: n, html: "", uri: "" }.
  // "files": something file-like is being dragged (types has "Files", or an item of kind "file"); the page takes it like the Attach button.
  // "link": a link / image dragged from another web page (uri-list or html, no file); only a drop can tell an image from a plain link.
  // "other": selected text and the like, which keep the browser's own behaviour.
  var DROP_HINT = "Drop an image file, or use Attach";
  function has(list, v) { return !!list && Array.prototype.indexOf.call(list, v) >= 0; }
  function dragKind(dt) {
    if (!dt) { return "other"; }
    if (has(dt.types, "Files")) { return "files"; }
    var it = dt.items;
    if (it) { for (var i = 0; i < it.length; i++) { if (it[i] && it[i].kind === "file") { return "files"; } } }
    return has(dt.types, "text/uri-list") || has(dt.types, "text/html") ? "link" : "other";
  }
  function webImage(html, uri) {
    return /<img\b/i.test(String(html || "")) || /\.(jpe?g|png|gif|webp|heic|heif|bmp|avif|svg)(\?|#|$)/i.test(String(uri || "").split("\n")[0].trim());
  }
  // What a drop is: "files" when a file came with it; "webimage" for an image dragged from another page without one (the hint is shown,
  // its address is never put into the message); "other" for everything else (text keeps inserting natively).
  function dropKind(dt) {
    if (!dt) { return "other"; }
    if ((dt.files | 0) > 0) { return "files"; }
    var k = dragKind(dt);
    if (k === "files") { return "files"; }
    return k === "link" && webImage(dt.html, dt.uri) ? "webimage" : "other";
  }

  var api = { DROP_HINT: DROP_HINT, dragKind: dragKind, dropKind: dropKind, webImage: webImage, OVERHEAD: OVERHEAD, MAX_ATTACHMENTS: MAX_ATTACHMENTS, FALLBACK_LIMIT: FALLBACK_LIMIT, MAX_SUBJECT: MAX_SUBJECT, ACCEPT: ACCEPT,
              BETA: BETA, normType: normType, kindOf: kindOf, fmt: fmt, utf8Len: utf8Len, limitFor: limitFor, canMms: canMms, used: used,
              budget: budget, meter: meter, announcement: announcement, newChip: newChip, reduce: reduce, find: find, sendState: sendState,
              sendLabel: sendLabel, readyIds: readyIds, errorText: errorText, retryable: retryable, sendErrorText: sendErrorText,
              reasonText: reasonText, display: display, sender: sender, gallery: gallery, groupLine: groupLine, isImage: isImage };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; } else { root.SGAttach = api; }
})(this);
