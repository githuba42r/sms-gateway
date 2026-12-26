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
  test("manifest." + t + ": storage + contextMenus only (no identity: no browser-window sign-in), no host permissions, signin.html not exposed", () => {
    const m = JSON.parse(fs.readFileSync(path.join(root, "manifest." + t + ".json"), "utf8"));
    // every sign-in is approved on the phone (user ruling, spec section 9): no identity.launchWebAuthFlow, so no identity permission
    assert.deepStrictEqual(m.permissions, ["storage", "contextMenus"]);
    assert.ok(!("web_accessible_resources" in m), "signin.html is opened by the extension itself, not exposed to pages");
    assert.ok(!("content_scripts" in m) && !("host_permissions" in m));
    assert.ok(!("content_security_policy" in m), "default MV3 CSP stays");
    // Host patterns belong in optional_host_permissions in both browsers (Firefox 128+ accepts it; optional_permissions for
    // hosts is deprecated there and not allowed in Chrome MV3). http://*/* stays so private-network http servers can be
    // granted; client.js refuses plain http to anything but localhost / private hosts (serverProblem).
    assert.deepStrictEqual(m.optional_host_permissions, ["https://*/*", "http://*/*"]);
    assert.ok(!("optional_permissions" in m), "no host patterns in optional_permissions");
    if (t === "firefox") { assert.ok(parseInt(m.browser_specific_settings.gecko.strict_min_version, 10) >= 128, "optional_host_permissions needs Firefox 128"); }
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

test("the extension's sanitize.js is the web app's, byte for byte", () => {
  const a = fs.readFileSync(path.join(root, "src", "sanitize.js"), "utf8");
  const b = fs.readFileSync(path.join(root, "..", "server", "smsgw", "web", "static", "sanitize.js"), "utf8");
  assert.strictEqual(a, b);
});
test("popup.html loads sanitize.js before popup.js", () => {
  const h = fs.readFileSync(path.join(root, "src", "popup.html"), "utf8");
  assert.ok(h.indexOf("sanitize.js") > 0 && h.indexOf("sanitize.js") < h.indexOf("popup.js"));
});

test("every page that loads client.js loads oauth.js, keystore.js, contactcache.js and phoneoauth.js before it", () => {
  for (const page of ["popup.html", "options.html", "signin.html"]) {
    const h = fs.readFileSync(path.join(root, "src", page), "utf8"), c = h.indexOf('src="client.js"');
    assert.ok(c > 0, page);
    for (const dep of ["oauth.js", "keystore.js", "contactcache.js", "phoneoauth.js"]) { const i = h.indexOf('src="' + dep + '"'); assert.ok(i > 0 && i < c, page + ": " + dep); }
  }
});

test("sign-in tab: server + email or mobile, the primary 'Sign in with your phone', no browser-window route", () => {
  const s = fs.readFileSync(path.join(root, "src", "signin.html"), "utf8");
  const b = /<button id="start"([^>]*)>([^<]*)<\/button>/.exec(s);
  assert.ok(b && /type="submit"/.test(b[1]) && /class="primary"/.test(b[1]));
  assert.match(b[1], /aria-label="Sign in with your phone"/); assert.match(b[1], /title="Sign in with your phone"/);
  assert.deepStrictEqual([...s.matchAll(/<input\b[^>]*id="([^"]+)"/g)].map((m) => m[1]), ["server", "identifier", "code", "use-recovery"]);
  for (const id of ["number", "countdown", "resend", "cancel", "code-submit", "code-cancel", "lost-send", "restart", "close"]) { assert.ok(s.includes('id="' + id + '"'), id); }
  assert.ok(!/browser window|Google|password|id="oauth"|Use an API token/i.test(s), "no secondary browser-window sign-in");
  for (const bt of s.matchAll(/<button\b([^>]*)>/g)) { assert.ok(/aria-label=/.test(bt[1]) && /title=/.test(bt[1]), bt[0]); }
  assert.match(s, /<span id="countdown" role="timer"/);
  assert.match(s, /<main id="main">/, "aria-busy is set on main while a step runs");
});

test("no page has a token input or a manual API token option (popup, options, sign-in)", () => {
  for (const page of ["popup.html", "options.html", "signin.html"]) {
    const h = fs.readFileSync(path.join(root, "src", page), "utf8");
    for (const m of h.matchAll(/<(?:input|textarea)\b[^>]*>/g)) {
      assert.ok(!/token|bearer|smsgw_/i.test(m[0]), page + ": " + m[0]);
      assert.ok(!/type="password"/.test(m[0]), page + ": " + m[0]);
    }
    // "Paste picture from clipboard" (roadmap E1) is fine; pasting a token is not
    assert.ok(!/API token|use-token|paste (?:an? |your )?(?:API |access )?token/i.test(h), page + " offers a manual API token");
  }
  const o = fs.readFileSync(path.join(root, "src", "options.html"), "utf8");
  assert.ok(!/<input\b/.test(o), "no server or token field in options");
  assert.match(o, /id="binding" role="status"/);
  for (const bt of o.matchAll(/<button\b([^>]*)>/g)) { assert.ok(/aria-label=/.test(bt[1]) && /title=/.test(bt[1]), bt[0]); }
  for (const f of fs.readdirSync(path.join(root, "src")).filter((x) => x.endsWith(".js"))) {
    const t = fs.readFileSync(path.join(root, "src", f), "utf8");
    assert.ok(!/launchWebAuthFlow|getRedirectURL|\.identity\b/.test(t), f + " still uses the identity API");
  }
});

test("popup: Refresh contacts is an icon-only button named by aria-label and title, live.js loads before popup.js", () => {
  const h = fs.readFileSync(path.join(root, "src", "popup.html"), "utf8");
  const b = /<button id="refresh-contacts"([^>]*)>([^<]*)<\/button>/.exec(h);
  assert.ok(b, "the button exists");
  assert.match(b[1], /aria-label="Refresh contacts"/); assert.match(b[1], /title="Refresh contacts"/);
  assert.ok(b[2].trim().length <= 8 && !/[A-Za-z]/.test(b[2]), "icon only, like the other header buttons");
  assert.ok(h.indexOf("refresh-contacts") < h.indexOf('id="view-send"'), "in the header: on the Send tab and the Messages list");
  assert.ok(h.indexOf('src="live.js"') > 0 && h.indexOf('src="live.js"') < h.indexOf('src="popup.js"'));
  const js = fs.readFileSync(path.join(root, "src", "popup.js"), "utf8");
  assert.ok(!/C\.contacts\(/.test(js), "no full download on open: names come from the cache");
  assert.match(js, /addEventListener\("pagehide", stopLive\)/);
});
