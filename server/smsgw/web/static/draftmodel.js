// DOM-free store of unsent message drafts, one per conversation (Conversations page) or per contact (Contacts composer)
// (tests/web/js/draftmodel.test.js). A draft is whatever the page hands over (text, subject, staged attachments...): this module only
// decides where it is kept and when it is forgotten, so a draft never follows the user to another recipient (final review H1, H2, H3).
//   save(key, d)  keep d under key (an empty draft is not kept)
//   take(key)     remove and return the draft for key, or null (a draft already sent comes back as null)
//   drop(key)     forget the draft and return it (the caller releases what it staged); null when there was none
//   has(key), keys(), size()
(function (root) {
  "use strict";

  function create(opts) {
    var isEmpty = (opts && opts.isEmpty) || function (d) { return !d; };
    var map = Object.create(null);
    function save(key, d) {
      key = String(key);
      if (!d || d.sent || isEmpty(d)) { delete map[key]; return; }
      map[key] = d;
    }
    function take(key) {
      key = String(key);
      var d = map[key] || null;
      delete map[key];
      return d && !d.sent ? d : null;
    }
    function drop(key) { var d = map[String(key)] || null; delete map[String(key)]; return d; }
    return { save: save, take: take, drop: drop, has: function (k) { return !!map[String(k)] && !map[String(k)].sent; },
             keys: function () { return Object.keys(map); }, size: function () { return Object.keys(map).length; } };
  }

  // The recipient a send is addressed to must be the one the composer shows: a draft that belongs to another number is refused.
  function sameTarget(draftTo, to) { return !draftTo || String(draftTo) === String(to); }

  var api = { create: create, sameTarget: sameTarget };
  if (typeof module === "object" && module.exports) { module.exports = api; } else { root.SGDraft = api; }
})(typeof self !== "undefined" ? self : this);
