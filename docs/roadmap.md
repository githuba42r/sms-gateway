# Roadmap: later stages

Items agreed but not built yet. Each becomes its own spec and plan when it is picked up.

## Stage 2 (the app): after the MVP

- Default SMS app role on the phone, and with it phone-side deletes synced from the web app.
- MMS delivery reports and group MMS.

## Browser extension: later tasks

### E1. Send attachments, and pick up images from the ImageTools extension or the clipboard

Goal: send a picture (MMS) from the extension's Send tab, including an image captured by the ImageTools extension or copied to the clipboard.

Findings (2026-12-26, read from `~/src/python/ImageTools/browser-addons`, v1.12.0):

- The ImageTools extension exposes **no** external messaging (no `externally_connectable`, no `onMessageExternal`). It captures (visible, full page,
  selection), uploads to the ImageTools server, and its content script has a **Copy** button that puts the crop on the system clipboard.
- So the lowest-friction integration needs nothing from ImageTools: read the image **from the clipboard** (`navigator.clipboard.read()` on a user gesture
  from a Paste button, plus the normal `paste` event in the message box; Chrome asks for `clipboardRead` or prompts, Firefox only offers the paste event).
  The ImageTools "Copy" button then feeds the SMS Gateway extension directly.
- A direct hand-off is possible with a small change in ImageTools: an `onMessageExternal` listener that answers "latest capture" to an allow-listed
  extension id (and `externally_connectable.ids` in its manifest), or a "Send via SMS Gateway" context-menu item that messages our extension. This needs the
  two published extension ids, so it waits for the store listings.
- Recommended order: (1) paste / drop / attach in the Send tab, (2) clipboard button, (3) the ImageTools hand-off.

Work: the extension token allow-list currently refuses attachments on purpose; this task adds `POST /api/v1/attachments` and `POST /api/v1/messages` with
`attachments` to it (same size and count limits as the web app, the app's client-side shrink to the carrier limit reused), MMS must be enabled for the
chosen phone, and the Send tab shows thumbnails with remove buttons.

### E2. Favourites for quick selection

Mark people and numbers as favourites in the Send tab and pick them with one click (a row of favourites above the To field, and ranked first in the typeahead).
Open points: store them per account on the server (so every browser and the web app agree) or only in the extension; whether a favourite is a contact, a
number, or either. Decide when the task is started.
