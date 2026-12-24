(function () {
  "use strict";
  var SG = window.SG;
  function load() {
    var f = document.getElementById("audit-filter"), qs = "?limit=200";
    if (f.action.value) { qs += "&action=" + encodeURIComponent(f.action.value); }
    if (f.target_type.value) { qs += "&target_type=" + encodeURIComponent(f.target_type.value); }
    SG.api("GET", "/api/v1/admin/audit" + qs).then(function (res) {
      if (!res.ok) { return; }
      var body = SG.clear(document.querySelector("#audit tbody"));
      document.getElementById("audit-empty").hidden = res.data.entries.length > 0;
      res.data.entries.forEach(function (e) {
        body.appendChild(SG.el("tr", {}, SG.el("td", { text: SG.fmtTime(e.ts, false) }),
          SG.el("td", { text: SG.clean((e.actor_id || "-").slice(0, 8)) }), SG.el("td", { text: e.action }),
          SG.el("td", { text: SG.clean((e.target_type || "") + (e.target_id ? " " + e.target_id.slice(0, 8) : "")) }),
          SG.el("td", { text: SG.clean(e.detail || "") })));
      });
    });
  }
  document.getElementById("audit-filter").addEventListener("submit", function (ev) { ev.preventDefault(); load(); });
  load();
})();
