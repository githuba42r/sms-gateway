(function () {
  "use strict";
  var SG = window.SG, SS = window.SGSetupStatus, SI = window.SGSetupIndicators;

  function cardNode(item) {
    var c = SS.card(item), v = c.view;
    var icon = SG.el("span", { class: "setup-icon" });
    SI.paintIcon(icon, v, true);       // the visible label beside it names the state
    return SG.el("section", { class: "card setup-card " + v.cls, "data-setup-id": c.id },
      SG.el("div", { class: "setup-head" }, icon, SG.el("h2", { text: c.title }), SG.el("span", { class: "setup-label", text: v.label })),
      SG.el("p", { class: "muted", text: c.detail }),
      c.href ? SG.el("p", {}, SG.el("a", { href: c.href, text: item.state === "complete" ? "Open" : "Set up" })) : null);
  }

  SI.load().then(function (payload) {
    var box = document.getElementById("setup-cards"), sum = document.getElementById("setup-summary");
    if (!payload) { sum.textContent = "Could not load the setup status."; return; }
    sum.textContent = SS.summary(payload.items).text;
    SG.clear(box);
    payload.items.forEach(function (item) { box.appendChild(cardNode(item)); });
  });
})();
