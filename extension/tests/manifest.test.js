"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const root = path.join(__dirname, "..");

for (const t of ["chrome", "firefox"]) {
  test("manifest." + t, () => {
    const m = JSON.parse(fs.readFileSync(path.join(root, "manifest." + t + ".json"), "utf8"));
    for (const k of ["manifest_version", "name", "version", "action", "icons", "options_ui", "background", "permissions"]) {
      assert.ok(k in m, "missing " + k);
    }
    assert.strictEqual(m.manifest_version, 3);
    for (const size of ["16", "32", "48", "128"]) {
      for (const p of [m.icons[size], m.action.default_icon[size]]) {
        assert.ok(p, "icon " + size);
        const f = path.join(root, p);
        assert.ok(fs.existsSync(f), p + " exists");
        const b = fs.readFileSync(f);
        assert.strictEqual(b.readUInt32BE(16), Number(size)); // PNG IHDR width
        assert.strictEqual(b.readUInt32BE(20), Number(size));
      }
    }
    assert.ok(fs.existsSync(path.join(root, m.action.default_popup)));
  });
}

for (const t of ["chrome", "firefox"]) {
  test("manifest." + t + " adds no permissions for phone sign-in and does not expose signin.html", () => {
    const m = JSON.parse(fs.readFileSync(path.join(root, "manifest." + t + ".json"), "utf8"));
    assert.deepStrictEqual(m.permissions, ["storage", "contextMenus"]);
    assert.ok(!("web_accessible_resources" in m), "signin.html is opened by the extension itself, not exposed to pages");
    assert.ok(!("content_scripts" in m) && !("host_permissions" in m));
    assert.ok(!("content_security_policy" in m), "default MV3 CSP stays");
    const optional = t === "chrome" ? m.optional_host_permissions : m.optional_permissions;
    assert.deepStrictEqual(optional, ["https://*/*", "http://*/*"]);
  });
}

test("signin.html: local scripts only, no inline script or handler, every file exists, buttons are named", () => {
  const src = path.join(root, "src");
  const html = fs.readFileSync(path.join(src, "signin.html"), "utf8");
  for (const m of html.matchAll(/<script\b([^>]*)>/g)) {
    assert.match(m[1], /\bsrc="[a-z]+\.js"/, "inline or remote script: " + m[0]);
  }
  assert.ok(!/\son[a-z]+\s*=/.test(html), "inline event handler");
  assert.ok(!/<script[^>]*>\s*\S/.test(html.replace(/<script[^>]*src=[^>]*><\/script>/g, "")), "inline script body");
  for (const m of html.matchAll(/(?:src|href)="([a-z]+\.(?:js|css|html))"/g)) { assert.ok(fs.existsSync(path.join(src, m[1])), m[1]); }
  for (const b of html.matchAll(/<button\b([^>]*)>([^<]*)<\/button>/g)) { assert.ok(/aria-label=/.test(b[1]) || b[2].trim(), "unnamed button: " + b[0]); }
  assert.ok(/aria-live="polite"/.test(html) && /role="status"/.test(html));
});
