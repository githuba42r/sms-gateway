# Task 67: per-conversation / per-contact composer drafts (final review H1, H2, H3)

## Design
- `static/draftmodel.js` (DOM-free, `SGDraft`): `create({isEmpty})` -> `save / take / drop / has / keys / size`; empty drafts are not
  kept; a draft flagged `sent` is never restored; `sameTarget(draftTo, to)` for the submit-time assertion.
- `static/mms.js`: the compose state (chips, files, xhrs, subject, text, `to`, `label`) is now ONE draft object (`cur`).
  `SGMms.swap(next, to, label)` parks the visible draft (text and subject read from the page) and shows `next` or an empty one;
  `dispose(d)` releases a parked draft's staged uploads; `isEmpty`, `isCurrent`, `setTo`. Fit / upload async work holds the draft it
  started in, so uploads in a parked draft finish into it and show their chip state on return.
- Submit: `compose.js` passes `to` to `opts.extra(to)`; mms refuses with "prepared for another recipient" if the draft's `to` differs
  from the open conversation / chosen number. `#text` is cleared on success only if it still holds the sent text and the conversation
  is still the one sent to (also fixes L5). A send that completes after the user left marks that parked draft `sent` (never restored)
  and no longer clears or closes whatever is open now.
- Expiry: on `unknown_attachment` the sent draft's ready chips are probed (`GET /api/v1/attachments/<id>` with `Range`), and only the
  chips answering 404 are dropped, with "<name> expired and was removed from the message. Attach it again."
- `conversations.js show()`: drafts keyed by conversation number; leaving parks, arriving restores (or empty). Row drop opens the
  target's own draft and adds the files to it.
- `contactspage.js`: drafts keyed by contact id (wrapper `{d, number}`). `closeComposer("keep"|"discard"|"sent")`. Escape, the close
  button, another contact's composer and opening a Delete confirm all KEEP (park) the draft. New icon-only trash control `#cp-discard`
  ("Discard this message and its attached files") is the explicit discard. The close button is relabelled "Close the message panel (your
  draft is kept)". Number choice is per draft (first number for a contact without one). Deleting a contact drops its draft and
  DELETEs its staged uploads.
- Messages page (`home.js`): a separate page, nothing carries over between pages; the multi-recipient send is one request and `to`
  is a list, so the draft `to` stays empty there (no assertion), checked in Chromium (two jobs, composer cleared).

## Tests
- node: `tests/web/js/draftmodel.test.js` (A->B->A, send clears only own, sent-while-parked, discard, expiry-safe re-save, keys, sameTarget).
- pytest: `tests/web/test_task67_drafts.py` (script order, discard/close controls and labels, icon lint, glue strings).
- Chromium: `task-67-shots/scripts/{serve67.py,verify67.py,cdp.py}`; screenshots in `task-67-shots/`. Reproduces H1 (attach for Ann,
  click Bob: Bob is clean, Bob's SMS goes to Bob only, Ann's draft returns; row drop; submit-time refusal), expiry (one of two staged
  files deleted server-side), H2 (second contact clean, number reset, first draft restored), H3 (Escape, close button, Delete confirm
  keep; Discard clears; send clears only its own; delete drops staged files), Messages two-recipient MMS. 1280 light and 375 dark.

## Results
- node: all server/tests/web/js tests pass (402 before, plus 8 new in draftmodel.test.js).
- Chromium verify67.py: ALL OK at 1280 light and 375 dark, no console errors (the expiry scenario's deliberate 422/404 are filtered).
  At 375 px the thread covers the conversation list and the composer sheet covers the contact rows, so the script goes back to the
  list first (a real user must do the same; the draft is parked by that step) and activates contact-row buttons by script.
- Full server pytest (/tmp/.../scratchpad/task67-full.txt): 2086 passed, 6 skipped, 1 failed:
  tests/web/test_proxy_configs.py::test_caddy_full_has_every_required_piece ("max_size 1MiB" expected, the docs emit "1MB"). This is
  Task 66's docs change (commit 1f909f0), not touched here; it passed in my earlier tests/web run, so it moved under a concurrent edit.
  The known flake did not fail.

## Concerns
- The expiry probe uses `GET /api/v1/attachments/<id>` with a Range header; it relies on the server serving staged web uploads to the
  owner (it does) and answering 404 once expired.
- A parked draft's staged uploads are not released when the user simply never returns (server-side expiry applies).
