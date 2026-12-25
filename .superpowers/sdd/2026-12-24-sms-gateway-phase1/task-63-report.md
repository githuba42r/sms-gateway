# Task 63: green confirmation messages auto-dismiss (15 s) with a close button

Mechanism: `static/toastmodel.js` (DOM-free; window.SGToast: create/hold/dismiss/cancel, setDuration, 15000 ms + 400 ms fade; reduced
motion removes at once). `app.js`: `SG.toast.attach/show/setDuration/duration`. `SG.flash(msg,"ok")` now attaches it (older message's
controller is cancelled first, so no stale timer). Close button = iconButton x, label/title "Dismiss message", no text (live region says the
message once; closing says nothing). Hover or focus inside holds the timer; leaving restarts the full duration.
Fixed aria-live elements (device sync notes in devices.js, home contacts-note in recipientfield.js) use `SG.toast.show`: emptied, not removed.
Device note age is kept in state so the 15 s card re-render does not restart the timer.

Covered (all via SG.flash "ok"): Devices (Saved, Default SIM saved, Renamed, Resync requested, Queued), contacts saved/deleted, conversations
deleted/queued, tokens/webhooks created, admin auth/email/users/FCM flashes, security 2FA on/off, signup, copy confirmation. Plus device note spans and the contacts-note.

Exempt (unchanged): pairing success panel (own 30 s), recovery codes / API token / TOTP secrets shown in their own panels (only the one-line
flash preceding them auto-dismisses, the codes themselves do not), inline-status / done-when / status-line / pair-status ok indicators on the
admin wizards (persistent state, not confirmations), copymsg (already clears itself after 3 s), warn/error flashes, badges.

Tests: node toastmodel.test.js (11), pytest tests/web/test_task63_toast.py (7), headless Chromium scripts/verify63.py at 1280 light and
375 dark, all ok incl. one real 15 s run (fade at ~15 s, gone ~0.4 s later), no console errors.
