// Right-click a selected phone number: "Text this number" opens the popup with it filled in.
var api = self.browser || self.chrome;
api.runtime.onInstalled.addListener(function () {
  api.contextMenus.create({ id: "sg-text", title: "Text this number", contexts: ["selection"] });
});
api.contextMenus.onClicked.addListener(function (info) {
  var n = String(info.selectionText || "").replace(/[^\d+]/g, "");
  api.storage.session.set({ prefill: n }, function () {
    if (api.action && api.action.openPopup) { api.action.openPopup().catch(function () {}); }
  });
});
