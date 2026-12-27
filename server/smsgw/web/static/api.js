// Fetch / CSRF / redirect layer. Touches no globals at load: everything comes in through `env`, so it
// runs under node with stubs (tests/web/js/api.test.js).
//   env.fetch(url, opts) -> Promise<Response>;  env.redirect(url);  env.isPublicPage() -> bool
// Public pages (login, setup, signup, and the emailed-link pages invite / verify-email / totp-recover /
// password-reset) have no session: their writes carry no CSRF token and a 401 is an ordinary result. On every
// other page a 401 means the session ended, so we go to /login, and every write carries X-CSRF-Token. The public
// list is deliberately explicit (PUBLIC_PAGES) and is asserted by tests/web/js/api.test.js.
(function (root) {
  "use strict";
  var PUBLIC_PAGES = ["login", "setup", "signup", "invite", "verify-email", "totp-recover", "password-reset"];
  function isPublic(page) { return PUBLIC_PAGES.indexOf(page) !== -1; }

  function create(env) {
    var csrfToken = null;

    var UNAUTH = {};
    function httpError(status) { var e = new Error("http " + status); e.httpStatus = status; return e; }

    // Resolves the token, or UNAUTH (after redirecting) when there is no session.
    function getCsrf(force) {
      if (csrfToken && !force) { return Promise.resolve(csrfToken); }
      return env.fetch("/api/v1/auth/csrf", { credentials: "same-origin" }).then(function (r) {
        if (r.status === 401) { env.redirect("/login"); return UNAUTH; }
        if (!r.ok) { throw httpError(r.status); }
        return r.json().then(function (j) {
          if (!j || !j.csrf_token) { throw httpError(r.status); }
          csrfToken = j.csrf_token;
          return csrfToken;
        }, function () { throw httpError(r.status); });
      });
    }

    // Always resolves {status, ok, data}; a network failure is {status: 0, ok: false, data: null}.
    function api(method, path, body, retried) {
      var write = method !== "GET" && method !== "HEAD";
      var pre = (write && !env.isPublicPage()) ? getCsrf(false) : Promise.resolve(null);
      return pre.then(function (tok) {
        if (tok === UNAUTH) { return { status: 401, ok: false, data: null, skipped: true }; }
        var headers = {};
        if (body !== undefined) { headers["Content-Type"] = "application/json"; }
        if (tok) { headers["X-CSRF-Token"] = tok; }
        return env.fetch(path, { method: method, headers: headers, credentials: "same-origin",
                                 body: body === undefined ? undefined : JSON.stringify(body) });
      }).then(function (r) {
        if (r.skipped) { return { status: 401, ok: false, data: null }; }
        return r.text().then(function (t) {
          var data = null;
          try { data = t ? JSON.parse(t) : null; } catch (e) { data = null; }
          if (r.status === 401 && !env.isPublicPage()) { env.redirect("/login"); }
          if (r.status === 403 && write && !retried && !env.isPublicPage() && data && /CSRF/i.test(data.error || "")) {
            csrfToken = null;
            return getCsrf(true).then(function (tk) {
              return tk === UNAUTH ? { status: 401, ok: false, data: null } : api(method, path, body, true);
            });
          }
          return { status: r.status, ok: r.ok, data: data };
        });
      }).catch(function (e) {
        return { status: (e && e.httpStatus) || 0, ok: false, data: null };
      });
    }

    return { api: api };
  }

  var api = { create: create, PUBLIC_PAGES: PUBLIC_PAGES, isPublic: isPublic };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGApiLayer = api; }
})(this);
