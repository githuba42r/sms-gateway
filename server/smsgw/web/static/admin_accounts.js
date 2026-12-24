(function () {
  "use strict";
  var SG = window.SG;

  function decide(a, verb) {
    SG.api("POST", "/api/v1/admin/accounts/" + a.id + "/" + verb, {}).then(function (res) {
      SG.flash(res.ok ? "Account " + verb + "d." : SG.errorText(res), res.ok ? "ok" : "error");
      load();
    });
  }

  function load() {
    SG.api("GET", "/api/v1/admin/accounts?status=pending").then(function (res) {
      var accts = (res.data && res.data.accounts) || [];
      var body = SG.clear(document.querySelector("#pending tbody"));
      document.getElementById("pending-empty").hidden = accts.length > 0;
      accts.forEach(function (a) {
        body.appendChild(SG.el("tr", {},
          SG.el("td", { text: SG.clean(a.username) }), SG.el("td", { text: SG.fmtTime(a.created_ts, false) }),
          SG.el("td", { class: "actions" },
            SG.el("button", { type: "button", class: "small", text: "Approve", onclick: function () { decide(a, "approve"); } }),
            SG.el("button", { type: "button", class: "danger small", text: "Reject", onclick: function () {
              if (window.confirm("Reject " + SG.clean(a.username) + "?")) { decide(a, "reject"); } } }))));
      });
    });
  }
  load();
})();
