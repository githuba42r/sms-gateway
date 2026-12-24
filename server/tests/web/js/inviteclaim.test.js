const test = require("node:test");
const assert = require("node:assert");
const path = require("node:path");
const { create, messageFor } = require(path.join(__dirname, "../../../smsgw/web/static/inviteclaim.js"));

function harness(result) {
  const log = [], ev = [];
  const api = (m, u, b) => { log.push([m, u, b]); return Promise.resolve(result); };
  const c = create({ api, ui: { flash: (m) => ev.push(["flash", m]), busy: (b) => ev.push(["busy", b]),
                                redirect: (u) => ev.push(["redirect", u]) } });
  return { c, log, ev };
}

test("claim posts the token then redirects to /login (never to a server-supplied URL)", async () => {
  const h = harness({ status: 200, ok: true, data: { ok: true, masked_email: "i***@x.com", next: "https://evil.example/" } });
  await h.c.claim("TOK");
  assert.deepStrictEqual(h.log, [["POST", "/api/v1/auth/invite/claim", { token: "TOK" }]]);
  assert.deepStrictEqual(h.ev.filter((e) => e[0] === "redirect"), [["redirect", "/login"]]);
  assert.deepStrictEqual(h.ev.filter((e) => e[0] === "busy").map((e) => e[1]), [true, false]);
});

test("a dead link shows the invitation message and does not redirect", async () => {
  const h = harness({ status: 400, ok: false, data: { error: "invalid_or_expired" } });
  await h.c.claim("TOK");
  assert.ok(!h.ev.some((e) => e[0] === "redirect"));
  assert.match(h.ev.find((e) => e[0] === "flash")[1], /invalid, was already used or has expired/);
});

test("rate limit, network and unknown failures have their own text", () => {
  assert.match(messageFor({ status: 429, ok: false, data: { error: "rate_limited" } }), /Too many attempts/);
  assert.match(messageFor({ status: 0, ok: false, data: null }), /Could not reach the server/);
  assert.match(messageFor({ status: 500, ok: false, data: null }), /Could not start Google sign-in/);
});

test("a second click while busy is ignored", async () => {
  const h = harness({ status: 200, ok: true, data: {} });
  await Promise.all([h.c.claim("T"), h.c.claim("T")]);
  assert.strictEqual(h.log.length, 1);
});
