// Account security, "Google accounts" card: what is shown and said, DOM-free so it runs under node
// (tests/web/js/googlelinksmodel.test.js). The server decides and enforces everything; this only mirrors its rules for the UI.
//   view(data, me) -> { rows, canLink, banner, none, off, full, limit }
//     data: GET /api/v1/account/google {links, limit, enabled, required};  me: {role, hasPassword}
(function (root) {
  "use strict";
  var VIA = { invitation: "linked when the invitation was accepted", signup: "linked at Google signup", profile: "linked here" };

  function label(link) {
    return (link && typeof link.email === "string" && link.email) ? link.email : "Google account (no email recorded)";
  }

  // removing the last link would leave no way in (no password), or would give a non-administrator back the password sign-in
  // that "Google sign-in required" took away
  function removable(n, data, me) {
    if (n > 1) { return true; }
    if (!me.hasPassword) { return false; }
    return !(data.required && me.role !== "admin");
  }

  function view(data, me) {
    data = data || {};
    me = me || {};
    var links = Array.isArray(data.links) ? data.links : [];
    var limit = typeof data.limit === "number" ? data.limit : 5;
    var canRemove = removable(links.length, data, me);
    return {
      rows: links.map(function (l) {
        return { id: l.id, label: label(l), via: VIA[l.via] || "linked", linkedTs: l.linked_ts || null,
                 lastUsedTs: l.last_used_ts || null, removable: canRemove };
      }),
      limit: limit,
      canLink: !!data.enabled && links.length < limit,
      off: !data.enabled,
      full: !!data.enabled && links.length >= limit,
      none: links.length === 0,
      // grandfathered (spec §3.5): Google sign-in required, a user account with no link yet keeps its password until it links one
      banner: !!data.required && me.role !== "admin" && links.length === 0
    };
  }

  var ERRORS = {
    google_already_linked: "This Google account is already linked to an account on this server. A Google account can belong to one account only.",
    google_link_limit: "The maximum number of Google accounts is linked. Unlink one first.",
    google_email_unverified: "Google has not verified the email address of this Google account, so it cannot be linked. Verify it with Google or choose another Google account.",
    google_disabled: "Google sign-in is not switched on for this server.",
    invalid_id_token: "Google sign-in could not be verified. Try again.",
    needs_credentials: "Set a password and an email address on your account first, then the last Google account can be unlinked.",
    last_sign_in_method: "This is the last way to sign in to your account. Link another Google account first.",
    not_found: "That Google account is no longer linked (reload the page)."
  };
  function errorText(code) { return ERRORS[code] || null; }

  // Settings > Authentication, step 3, "Require Google sign-in". auth = GET /api/v1/admin/auth; ctx = {sdkVendored}.
  // It can be switched on only while Google sign-in is enabled, configured and its script vendored (the server answers
  // 422 google_not_ready otherwise), so the checkbox is disabled until then (unless it is already on: it can always go off).
  function requiredView(auth, ctx) {
    var a = auth || {}, c = ctx || {};
    var available = !!(a.firebase_enabled && a.firebase_configured && c.sdkVendored !== false), on = !!a.google_required;
    var text = on
      ? "✓ Google sign-in is required: users sign in with Google. Users who have not linked a Google account yet keep their password until they link one; administrators always keep theirs (/admin/login)."
      : available ? "Off: users may also sign in with a password."
      : "Available once Google sign-in (step 4) is on and its login button works.";
    return { checked: on, disabled: !available && !on, done: on, text: text };
  }

  var api = { view: view, label: label, errorText: errorText, requiredView: requiredView };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; }
  else { root.SGGoogleLinksModel = api; }
})(this);
