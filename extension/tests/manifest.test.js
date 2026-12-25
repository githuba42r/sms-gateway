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
