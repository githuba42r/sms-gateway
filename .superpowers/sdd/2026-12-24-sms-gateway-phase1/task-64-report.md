# Task 64: MMS attachments outside the Conversations thread

## What was built
- **Messages page** (`home.html`, `home.js`): the send card is the drop target (`SGMms.mount({pane: "send-card"})`), with the same
  Attach button, paste, chips + thumbnails, size meter against the selected device/SIM, subject field, Beta badge and the same
  refusal text (`A.sendState`/`canMms`) as the thread composer. `home.js` uses `SGMms.composeOptions(...)`; Ctrl+Enter, the
  recipient chip field and type-ahead are untouched; plain SMS unchanged (textarea stays `required` until a file is attached).
- **Multi-recipient**: one `POST /api/v1/messages` with `to` as a list (docs/api.md: "A `to` list creates one MMS job per recipient
  sharing the blobs; the first job takes over the staged ids"). Staged ids are used once, nothing is re-staged. Each job gets its own
  attachment ids (the blobs are shared). Verified: 2 recipients -> 2 MMS jobs with 2 attachments each.
- **Contacts page** (`contacts.html`, `contactspage.js`, `contactbookmodel.js`): dropping files on a contact row opens a composer
  popover (fixed, placed with popmodel.js; bottom sheet at <= 600 px) with the contact as recipient (number picker when several
  numbers, primary first), chips, message box, size meter, Beta/gating, Send + Ctrl+Enter, result flash, "Open conversation" link.
  Dragging files over a row highlights it and announces "Drop files to message <name>" via `SG.announce`; non-file drags are ignored.
  Keyboard/touch alternative: a new icon-only paperclip button on each row ("Message <contact> with attached files") opens the same
  composer; Escape or the close button discards staged files (server copies deleted). Compose/MMS code mounts lazily on first open,
  and files are added only after the device list loaded so they are fitted to the SIM's limit.
- **Conversation rows**: verified working in headless Chromium (drop on a left-list row opens that thread with the chip, uploads,
  not sent; the drag-row-to-trash drag still starts). No change to `conversations.js` was needed.
- **Shared glue** (`mms.js`, small hunks): `mount` takes `c.pane` (default `#conv-pane`), `composeOptions` chains a page's own
  `onSent`, new `SGMms.discard()` / `count()`. `mms.css` got the contact-row highlight and composer styles.

## Tests
- node: `contactbookmodel.test.js` (dropHint, numberChoices, hasFiles): 392 pass.
- pytest `tests/web/test_mms_everywhere_ui.py` (markup, script order, CSP-safe code, one request for multi recipients).
- Headless Chromium `task-64-shots/scripts/verify64.py` (+ `serve64.py`, temp server, fake MMS phone + a phone without `mms_send`):
  101 checks at 1280 light and 375 dark: drop on card -> chip -> Ctrl+Enter -> jobs; paste; multi-recipient; MMS-off refusal on
  Messages and in the contacts popover; device switch re-evaluates; contacts row drop highlight/announce, popover, send, flash,
  Escape/close discards; conversation row drop; no horizontal scroll; no console errors. Screenshots in `task-64-shots/`.

## Concerns
- If a multi-recipient send fails midway (e.g. the hourly MMS rate limit is hit after the first job), the staged ids are already
  consumed; retrying shows "a file is no longer available" and the user must attach again.
- Touch: dropping is not possible, so the Attach button is the path (tested at 375 via the picker).
