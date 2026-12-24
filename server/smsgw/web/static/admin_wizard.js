// DOM layer of the setup wizards. Every decision (first step, bounds, keys, hash, status icons) is in wizard.js; this file only
// reads the markup rendered by templates/_wizard.html and applies the view model. Without this script nothing is hidden:
// the steps simply stay stacked, each under its own heading.
(function () {
  "use strict";
  var W = window.SGWizard, SS = window.SGSetupStatus, SI = window.SGSetupIndicators;
  var roots = document.querySelectorAll("[data-wizard]");
  if (!W || !SS || !roots.length) { return; }
  var CLASSES = ["is-complete", "is-todo", "is-optional", "is-unknown"];
  var reduced = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  window.SGWizards = {};

  // Deep link into a nested tab bar (also used by admin_proxytabs.js once its tabs have changed the layout). Instant, no animation.
  window.SGWizardScroll = {
    toTabs: function (bar) {
      var nav = document.querySelector(".wizard-nav") || bar;
      var tabs = bar.querySelector(".tablist") || bar;       // only the tab BAR counts, not the (very tall) panel under it
      var plan = W.scrollPlan(nav.getBoundingClientRect().top, tabs.getBoundingClientRect().bottom, window.innerHeight);
      var el = plan.to === "stepper" ? nav : tabs;
      var y = el.getBoundingClientRect().top + (window.pageYOffset || 0) - 8;
      window.scrollTo(0, Math.max(0, y));
    }
  };

  function all(el, sel) { return Array.prototype.slice.call(el.querySelectorAll(sel)); }

  function init(rootEl) {
    var panels = all(rootEl, ".wizard-panel");
    if (!panels.length) { return; }
    var n = panels.length;
    var titles = panels.map(function (p) { return p.getAttribute("data-short") || p.getAttribute("data-title") || ""; });
    var statuses = panels.map(function (p) { return { kind: p.getAttribute("data-kind"), state: p.getAttribute("data-state") }; });
    var stepIds = panels.map(function (p) {
      return [p.id].concat(all(p, "[id]").map(function (e) { return e.id; })).filter(Boolean).map(String);
    }).map(function (ids) { return { ids: ids }; });
    var links = all(rootEl, ".wizard-steps a[data-step]");
    var items = all(rootEl, ".wizard-steps li");
    var select = rootEl.querySelector(".wizard-select");
    var compact = rootEl.querySelector(".wizard-compact-text");
    var back = rootEl.querySelector(".wizard-back"), next = rootEl.querySelector(".wizard-next");
    var cur = 0, touched = false, settled = false;

    function render() {
      var views = W.stepViews(titles, cur, statuses);
      views.forEach(function (v, i) {
        panels[i].hidden = v.panelHidden;
        var li = items[i], a = links[i];
        if (li) {
          CLASSES.forEach(function (c) { li.classList.remove(c); });
          li.classList.add(v.cls);
          li.classList.toggle("is-current", v.selected);
          var icon = li.querySelector(".setup-icon");
          if (icon) { window.SG.clear(icon); icon.appendChild(window.SG.icon(v.icon)); icon.setAttribute("aria-hidden", "true"); }
          var st = li.querySelector(".wizard-status");
          if (st) { st.textContent = v.label; }
        }
        if (a) { if (v.ariaCurrent) { a.setAttribute("aria-current", v.ariaCurrent); } else { a.removeAttribute("aria-current"); } }
        if (select && select.options[i]) { select.options[i].textContent = v.number + ". " + v.title + " (" + v.label + ")"; }
      });
      if (select) { select.value = String(cur); }
      if (compact) { compact.textContent = W.compactText(cur, n); }
      var p = W.pager(cur, n);
      if (back) { back.disabled = p.backDisabled; window.SG.setIcon(back, "arrow-left", p.backDisabled ? "Previous step" : "Previous step: " + views[cur - 1].title); }
      if (next) { next.disabled = p.nextDisabled; window.SG.setIcon(next, "arrow-right", p.nextDisabled ? "Next step" : "Next step: " + views[cur + 1].title); }
    }

    function reflect() {
      if (window.history && history.replaceState) {
        try { history.replaceState(null, "", W.hashFor(cur)); } catch (e) { /* file:// or sandboxed: the step still switches */ }
      }
    }

    // opts.focus: "heading" (buttons, jump) moves focus to the step heading; "stepper" (arrow keys) keeps it on the stepper.
    function show(i, opts) {
      var o = opts || {};
      cur = W.clamp(i, n);
      render();
      if (o.reflect !== false) { reflect(); }
      if (o.focus === "heading") {
        var h = panels[cur].querySelector(".wizard-heading");
        if (h) { h.focus(); }
      } else if (o.focus === "stepper" && links[cur]) { links[cur].focus(); }
      if (o.target) {
        var t = document.getElementById(o.target);
        // a link to one proxy tab scrolls the stepper/heading/tab bar into view, never the panel under the tab bar
        var bar = t && t.closest ? t.closest(".proxytabs") : null;
        if (bar) { window.SGWizardScroll.toTabs(bar); }
        else if (t && t.scrollIntoView) { t.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" }); }
      }
    }
    function user(i, opts) { touched = true; show(i, opts); }

    links.forEach(function (a, i) {
      a.addEventListener("click", function (ev) { ev.preventDefault(); user(i, { focus: "heading" }); });
      a.addEventListener("keydown", function (ev) {
        var t = W.keyTarget(cur, n, ev.key);
        if (t !== null) { ev.preventDefault(); user(t, { focus: "stepper" }); }
      });
    });
    if (back) { back.addEventListener("click", function () { user(W.move(cur, n, -1), { focus: "heading" }); }); }
    if (next) { next.addEventListener("click", function () { user(W.move(cur, n, 1), { focus: "heading" }); }); }
    if (select) { select.addEventListener("change", function () { user(parseInt(select.value, 10), { focus: "heading" }); }); }
    // buttons inside a step that say "go to step N" (data-goto-step)
    all(rootEl, "[data-goto-step]").forEach(function (b) {
      b.addEventListener("click", function (ev) { ev.preventDefault(); user(parseInt(b.getAttribute("data-goto-step"), 10) - 1, { focus: "heading" }); });
    });

    var fromHash = W.parseHash(location.hash, stepIds);
    rootEl.classList.add("is-ready");        // the only thing that lets the CSS hide the other steps
    cur = fromHash.step === null ? 0 : fromHash.step;
    render();
    if (fromHash.target) { show(cur, { reflect: false, target: fromHash.target }); }
    window.addEventListener("hashchange", function () {
      var p = W.parseHash(location.hash, stepIds);
      if (p.step !== null) { touched = true; show(p.step, { reflect: false, target: p.target }); }
    });

    var ctl = {
      count: n,
      current: function () { return cur; },
      select: function (i) { user(i, { focus: "heading" }); },
      setStatus: function (i, item) { statuses = W.applyItem(statuses, i, item); render(); },
      // first batch of statuses is in: open the first required step that is not complete, once, unless the address or
      // the person already chose a step
      settle: function () {
        if (settled) { return; }
        settled = true;
        if (touched || fromHash.step !== null) { return; }
        var i = W.initialStep(statuses, null);
        if (i !== cur) { show(i, {}); }
      }
    };
    window.SGWizards[rootEl.getAttribute("data-wizard")] = ctl;

    if (rootEl.getAttribute("data-wizard-status") === "setup" && SI) {
      SI.load().then(function (payload) {
        var by = SS.byId(payload);
        panels.forEach(function (p, i) {
          var item = by[p.getAttribute("data-wizard-setup-id")];
          if (item) { statuses = W.applyItem(statuses, i, item); }
        });
        render();
        ctl.settle();
      });
    }
  }

  Array.prototype.forEach.call(roots, init);
})();
