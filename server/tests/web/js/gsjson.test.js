const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const G = require(path.join(__dirname, "../../../smsgw/web/static/gsjson.js"));
const SAMPLE = fs.readFileSync(path.join(__dirname, "fixtures/google-services.sample.json"), "utf8");

function mk(clients, extra) {
  return JSON.stringify(Object.assign({
    project_info: { project_number: "111", project_id: "proj-x" },
    client: clients, configuration_version: "1" }, extra || {}));
}
function cl(pkg, appId, key) {
  const c = { client_info: { mobilesdk_app_id: appId, android_client_info: { package_name: pkg } } };
  if (key !== null) { c.api_key = [{ current_key: key || "KEY-" + pkg }]; }
  return c;
}

test("real sample: four values extracted", () => {
  const r = G.parse(SAMPLE);
  assert.strictEqual(r.ok, true);
  assert.deepStrictEqual(r.options, {
    projectId: "example-project-0000", applicationId: "1:000000000000:android:0000000000000000fixture",
    apiKey: "FIXTURE-DUMMY-API-KEY", gcmSenderId: "000000000000" });
  assert.match(G.successText(r.options), /Filled projectId example-project-0000 from google-services\.json — review and press Save/);
});

test("picks the client matching the package among several", () => {
  const r = G.parse(mk([cl("com.other", "1:1:android:a"), cl(G.PACKAGE, "1:1:android:b", "KEY-B")]));
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.options.applicationId, "1:1:android:b");
  assert.strictEqual(r.options.apiKey, "KEY-B");
});

test("falls back to the only client when its package differs", () => {
  const r = G.parse(mk([cl("com.other", "1:1:android:a")]));
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.options.applicationId, "1:1:android:a");
  assert.ok(r.warning && /com\.other/.test(r.warning));
});

test("ambiguous: several clients, none match the package", () => {
  const r = G.parse(mk([cl("com.a", "1:1:android:a"), cl("com.b", "1:1:android:b")]));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.code, "no_client_for_package");
  assert.match(r.message, /no client for package com\.a42r\.smsgateway — add an Android app with that package name in Firebase/i);
});

test("no clients at all", () => {
  const r = G.parse(mk([]));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.code, "no_client_for_package");
});

test("missing api_key", () => {
  const r = G.parse(mk([cl(G.PACKAGE, "1:1:android:a", null)]));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.code, "missing_fields");
  assert.match(r.message, /apiKey/);
});

test("missing project_number and app id are named", () => {
  const o = JSON.parse(mk([cl(G.PACKAGE, "", "K")]));
  delete o.project_info.project_number;
  const r = G.parse(JSON.stringify(o));
  assert.strictEqual(r.code, "missing_fields");
  assert.match(r.message, /gcmSenderId/); assert.match(r.message, /applicationId/);
});

test("service-account JSON is redirected to the other box", () => {
  const r = G.parse(JSON.stringify({ type: "service_account", project_id: "p", private_key: "x", client_email: "e" }));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.code, "service_account");
  assert.match(r.message, /service-account key/);
  assert.match(r.message, /Service-account key box/);
  assert.ok(!/private_key|"x"/.test(r.message));
});

test("oauth client secret and other JSON are rejected", () => {
  assert.strictEqual(G.parse(JSON.stringify({ installed: { client_id: "a" } })).code, "oauth_client");
  assert.strictEqual(G.parse(JSON.stringify({ web: { client_id: "a" } })).code, "oauth_client");
  assert.strictEqual(G.parse(JSON.stringify({ hello: 1 })).code, "not_google_services");
  assert.strictEqual(G.parse("[1,2]").code, "not_google_services");
  assert.strictEqual(G.parse(JSON.stringify({ project_info: {}, client: "x" })).code, "not_google_services");
});

test("invalid JSON and empty input", () => {
  assert.strictEqual(G.parse("{nope").code, "invalid_json");
  assert.strictEqual(G.parse("   ").code, "empty");
  assert.strictEqual(G.parse(null).code, "empty");
});

test("oversized input is rejected before parsing", () => {
  const big = "x".repeat(G.MAX_BYTES + 1);
  const r = G.parse(big);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.code, "too_large");
  assert.strictEqual(G.checkSize(G.MAX_BYTES + 1), false);
  assert.strictEqual(G.checkSize(100), true);
});

test("errors never echo file content", () => {
  const r = G.parse(JSON.stringify({ type: "service_account", private_key: "SECRETKEYBYTES", project_id: "p", client_email: "e" }));
  assert.ok(!JSON.stringify(r).includes("SECRETKEYBYTES"));
});

// ---- Task 26 ----
test("a leading BOM is stripped before parsing", () => {
  const r = G.parse("﻿" + SAMPLE);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.options.projectId, "example-project-0000");
});

test("size is checked in bytes, consistently, for text and for files", () => {
  const twoByte = "é".repeat(G.MAX_BYTES / 2 + 1);          // fewer characters than MAX_BYTES but more bytes
  assert.ok(twoByte.length < G.MAX_BYTES);
  assert.strictEqual(G.byteLength(twoByte), G.MAX_BYTES + 2);
  assert.strictEqual(G.parse(twoByte).code, "too_large");
  assert.strictEqual(G.checkSize(G.MAX_BYTES), true);
  assert.strictEqual(G.checkSize(G.MAX_BYTES + 1), false);
});

test("the too-large message is an exported constant used by parse", () => {
  assert.match(G.TOO_LARGE_MESSAGE, /larger than 256 KB/);
  assert.strictEqual(G.parse("x".repeat(G.MAX_BYTES + 1)).message, G.TOO_LARGE_MESSAGE);
});

test("chooseSource: paste wins; an empty box re-applies the chosen file; nothing at all is the only error", () => {
  assert.deepStrictEqual(G.chooseSource("  {a}  ", "FILE"), { text: "  {a}  ", from: "paste" });
  assert.deepStrictEqual(G.chooseSource("", "FILE"), { text: "FILE", from: "file" });
  assert.deepStrictEqual(G.chooseSource("   \n", "FILE"), { text: "FILE", from: "file" });
  assert.deepStrictEqual(G.chooseSource("", null), { text: "", from: "none" });
  assert.deepStrictEqual(G.chooseSource(null, ""), { text: "", from: "none" });
});

test("pressing Load after a successful file load never errors (button re-reads the file)", () => {
  const picked = G.chooseSource("", SAMPLE);          // box was cleared by the change handler
  const r = G.parse(picked.text);
  assert.strictEqual(r.ok, true);
  assert.strictEqual(picked.from, "file");
});
