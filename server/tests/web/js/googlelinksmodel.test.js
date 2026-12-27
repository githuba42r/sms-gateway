const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const M = require(path.join(__dirname, "../../../smsgw/web/static/googlelinksmodel.js"));

const link = (id, extra) => Object.assign({ id: id, email: id + "@gmail.com", via: "profile", linked_ts: 10, last_used_ts: null }, extra);

test("rows: email or a fallback label, the via text, removable while another way in remains", () => {
  const v = M.view({ links: [link("a"), link("b", { email: null, via: "invitation", last_used_ts: 20 })], limit: 5, enabled: true },
                   { role: "user", hasPassword: false });
  assert.deepStrictEqual(v.rows.map((r) => r.label), ["a@gmail.com", "Google account (no email recorded)"]);
  assert.strictEqual(v.rows[1].via, "linked when the invitation was accepted");
  assert.strictEqual(v.rows[1].lastUsedTs, 20);
  assert.ok(v.rows.every((r) => r.removable));
  assert.strictEqual(v.canLink, true);
  assert.strictEqual(v.none, false);
});

test("the last link: never removable without a password, nor for a user while Google sign-in is required", () => {
  const one = { links: [link("a")], limit: 5, enabled: true };
  assert.strictEqual(M.view(one, { role: "user", hasPassword: false }).rows[0].removable, false);
  assert.strictEqual(M.view(one, { role: "user", hasPassword: true }).rows[0].removable, true);
  const req = Object.assign({ required: true }, one);
  assert.strictEqual(M.view(req, { role: "user", hasPassword: true }).rows[0].removable, false);
  assert.strictEqual(M.view(req, { role: "admin", hasPassword: true }).rows[0].removable, true);
});

test("link offered only while Google sign-in is on and under the limit", () => {
  const five = { links: ["a", "b", "c", "d", "e"].map((x) => link(x)), limit: 5, enabled: true };
  const v = M.view(five, { role: "user", hasPassword: true });
  assert.strictEqual(v.canLink, false);
  assert.strictEqual(v.full, true);
  const off = M.view({ links: [], limit: 5, enabled: false }, { role: "user", hasPassword: true });
  assert.strictEqual(off.canLink, false);
  assert.strictEqual(off.off, true);
  assert.strictEqual(off.none, true);
  assert.deepStrictEqual(M.view(null, null).rows, []);
});

test("banner: Google sign-in required, a user without a link (grandfathered); never for administrators", () => {
  const none = { links: [], limit: 5, enabled: true, required: true };
  assert.strictEqual(M.view(none, { role: "user", hasPassword: true }).banner, true);
  assert.strictEqual(M.view(none, { role: "admin", hasPassword: true }).banner, false);
  assert.strictEqual(M.view(Object.assign({}, none, { links: [link("a")] }), { role: "user" }).banner, false);
  assert.strictEqual(M.view(Object.assign({}, none, { required: false }), { role: "user" }).banner, false);
});

test("error texts for every link / unlink error code, none for unknown codes", () => {
  for (const code of ["google_already_linked", "google_link_limit", "google_email_unverified", "google_disabled",
                      "invalid_id_token", "last_sign_in_method", "not_found"]) {
    assert.ok(M.errorText(code), code);
  }
  assert.strictEqual(M.errorText("something_else"), null);
  assert.ok(!/other account|username/i.test(M.errorText("google_already_linked").replace("an account on this server", "")));
});

test("requiredView: off until Google sign-in is ready; an active requirement can always be switched off", () => {
  const ready = { firebase_enabled: true, firebase_configured: true };
  assert.deepStrictEqual(M.requiredView({}, {}).disabled, true);
  assert.strictEqual(M.requiredView(ready, { sdkVendored: false }).disabled, true);
  const off = M.requiredView(ready, { sdkVendored: true });
  assert.strictEqual(off.disabled, false);
  assert.strictEqual(off.checked, false);
  assert.strictEqual(off.done, false);
  const on = M.requiredView({ google_required: true }, { sdkVendored: false });
  assert.strictEqual(on.checked, true);
  assert.strictEqual(on.disabled, false);
  assert.ok(on.text.indexOf("/admin/login") !== -1);
});
