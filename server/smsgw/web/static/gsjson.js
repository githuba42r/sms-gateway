// DOM-free parser for the Firebase google-services.json (public client config). Runs under node
// (tests/web/js/gsjson.test.js) and in the browser (window.SGGoogleServices). Only the four public values are
// returned; the file's contents are never sent anywhere and never echoed in messages.
(function (root) {
  "use strict";

  var PACKAGE = "com.a42r.smsgateway";
  var MAX_BYTES = 256 * 1024;

  function fail(code, message) { return { ok: false, code: code, message: message }; }
  function isObj(x) { return x !== null && typeof x === "object" && !Array.isArray(x); }
  function str(x) { return typeof x === "string" ? x.trim() : ""; }

  var TOO_LARGE_MESSAGE = "That file is larger than 256 KB, so it is not a google-services.json.";

  // Size is always measured in bytes (UTF-8), for pasted text and for chosen files alike.
  function byteLength(text) {
    if (typeof TextEncoder !== "undefined") { return new TextEncoder().encode(text).length; }
    return unescape(encodeURIComponent(text)).length;
  }
  function checkSize(n) { return n <= MAX_BYTES; }

  // Which text the Load button should parse: the paste box when it holds something, else the file the person chose
  // earlier (choosing a file already loads it and empties the box, so the button must never fail after that).
  function chooseSource(pasted, fileText) {
    if (typeof pasted === "string" && pasted.trim()) { return { text: pasted, from: "paste" }; }
    if (typeof fileText === "string" && fileText.trim()) { return { text: fileText, from: "file" }; }
    return { text: "", from: "none" };
  }

  function pickClient(clients) {
    var i, pkg;
    for (i = 0; i < clients.length; i++) {
      pkg = isObj(clients[i]) && isObj(clients[i].client_info) && isObj(clients[i].client_info.android_client_info)
        ? clients[i].client_info.android_client_info.package_name : null;
      if (pkg === PACKAGE) { return { client: clients[i] }; }
    }
    if (clients.length === 1 && isObj(clients[0])) {
      var ci = clients[0].client_info, a = isObj(ci) && isObj(ci.android_client_info) ? ci.android_client_info : {};
      return { client: clients[0], other: str(a.package_name) || "an unnamed package" };
    }
    return null;
  }

  function parse(text) {
    if (typeof text === "string" && text.charCodeAt(0) === 0xFEFF) { text = text.slice(1); }
    if (typeof text !== "string" || !text.trim()) { return fail("empty", "Choose a google-services.json file or paste its contents first."); }
    if (text.charCodeAt(0) === 0xFEFF) { text = text.slice(1); }
    if (!checkSize(byteLength(text))) { return fail("too_large", TOO_LARGE_MESSAGE); }
    var o;
    try { o = JSON.parse(text); } catch (e) { return fail("invalid_json", "That is not valid JSON. Paste the complete, unmodified google-services.json."); }
    if (isObj(o) && (o.type === "service_account" || o.private_key)) {
      return fail("service_account", "This is a service-account key (a secret), not google-services.json. Put it in the Step 2 Service-account key box below, not here.");
    }
    if (isObj(o) && (o.installed || o.web)) {
      return fail("oauth_client", "This is an OAuth client secret file, not google-services.json. Download google-services.json from Project settings → General → Your apps.");
    }
    if (!isObj(o) || !isObj(o.project_info) || !Array.isArray(o.client)) {
      return fail("not_google_services", "This is not a google-services.json (it has no project_info and client sections). Download it from Project settings → General → Your apps → your Android app.");
    }
    var picked = pickClient(o.client);
    if (!picked) {
      return fail("no_client_for_package", "No client for package " + PACKAGE + " — add an Android app with that package name in Firebase, then download google-services.json again.");
    }
    var c = picked.client, ci = isObj(c.client_info) ? c.client_info : {};
    var key = "";
    if (Array.isArray(c.api_key)) {
      for (var i = 0; i < c.api_key.length && !key; i++) { key = isObj(c.api_key[i]) ? str(c.api_key[i].current_key) : ""; }
    }
    var options = { projectId: str(o.project_info.project_id), applicationId: str(ci.mobilesdk_app_id),
                    apiKey: key, gcmSenderId: str(o.project_info.project_number) };
    var missing = Object.keys(options).filter(function (k) { return !options[k]; });
    if (missing.length) {
      return fail("missing_fields", "google-services.json is missing: " + missing.join(", ") +
        " (project_info.project_id / project_number, client_info.mobilesdk_app_id, api_key[].current_key). Download a fresh copy.");
    }
    var r = { ok: true, options: options };
    if (picked.other) { r.warning = "No client uses package " + PACKAGE + "; used the only client (package " + picked.other + "). Check the values."; }
    return r;
  }

  function successText(options, warning) {
    return "Filled projectId " + options.projectId + " from google-services.json — review and press Save." + (warning ? " " + warning : "");
  }

  var api = { parse: parse, successText: successText, checkSize: checkSize, byteLength: byteLength, chooseSource: chooseSource,
              PACKAGE: PACKAGE, MAX_BYTES: MAX_BYTES, TOO_LARGE_MESSAGE: TOO_LARGE_MESSAGE };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGGoogleServices = api; }
})(this);
