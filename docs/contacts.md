# Synced contacts

The Messages page can suggest recipients from your phone's address book. This page explains what is synced, where it is
stored, who can see it, how to forget it and what to check when it does not work. The HTTP details are in the
[Contacts section of api.md](api.md#contacts).

## What is synced

For every contact on the phone: its name, its phone numbers and their labels (mobile, home, work ...). Nothing else (no
photos, e-mail addresses, notes or groups). The phone copies the whole address book as a *snapshot*: each upload replaces
the previous one, so contacts you delete on the phone disappear from the server after the next completed sync. A sync that
is interrupted half way deletes nothing.

Numbers are normalised to E.164 (`+61412345678`) with the server's default region. Numbers that are not valid (short codes,
free text) are stored but never suggested.

## Where it is stored

On the server, in its database, **encrypted at rest** with the server's master key (the same envelope encryption as message
bodies; the row id is bound into the ciphertext). Numbers also get a per-account keyed hash so they can be matched without
decrypting. Contacts are never written to logs. The browser keeps them **in page memory only**: they are loaded when you first
click into the recipient field, and they are gone when you close or reload the page (nothing goes to localStorage,
sessionStorage, IndexedDB or cookies).

## Who can see it

Only the account that owns the device (and API tokens of that account with the `read` scope). **Administrators cannot**: every
contacts endpoint answers an administrator with `403`, and no admin page, list or audit entry contains a name or a number
(the audit log records counts only, for example `contacts=1234 removed=2`). A server operator with access to both the database
and the master key file can of course decrypt anything, as with messages.

## Forgetting contacts

Contacts are deleted automatically when

- the device is unpaired (Devices page, or removed by an administrator),
- the account is deleted.

You can also delete them yourself, without unpairing:

- Messages page: the trash icon next to the recipient field ("Forget synced contacts") removes the contacts of **all** your
  devices.
- Devices page, card "Synced contacts": "Forget synced contacts from <device>" removes one device's contacts.

Both ask for confirmation in the page (tick "I understand", then "Forget"; Cancel or Escape aborts). The phone's own
address book is never touched. If Contacts sync is still switched on in the phone app, the phone copies its contacts again the
next time it syncs.

## Using it

Click into the **To** field and type a name (any part of a word) or digits of a number; up to 8 suggestions appear, best match
first (name words that start with what you typed, then names containing it, then numbers containing the digits; accents and
capitals do not matter). Use Up/Down/Home/End and Enter, or click or tap a suggestion. The chosen person becomes a chip; you
can add up to 20. You can also type any number (national like `0412 345 678` or `+61 412 345 678`) and press Enter or comma.
Backspace on an empty field removes the last chip; every chip has a "Remove ..." button.

The line under the field shows "Last synced <time> - N contacts". The refresh icon asks the phone to sync now (with several
devices it opens a short list to pick the device). The page then checks every 5 seconds for up to a minute and reloads the
contacts when the phone has finished.

## How the phone syncs

There is no separate opt-in switch in the phone app. If the owner grants the Android READ_CONTACTS permission (asked for in
the app's Setup checklist, with the reason: contacts go to your own server only), the phone syncs by itself: after
pairing, about once a day, and when the server rings the "sync contacts" push. If permission is denied nothing is uploaded
and the app does not nag. *(The Android side is built in a later task; the server side and the web page already work.)*

On the **Devices** page each device card has a **Sync contacts from <device>** icon button. It asks that phone to sync now and
shows the last sync ("Last synced <time> - N contacts") on the card. The card also has the **Forget synced contacts** button
(confirmation panel, see above). Messages for `202` (asked), `409` (phone offline or the push is not configured), `503`
and `429` appear next to the card's button.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| "No contacts synced yet. Enable Contacts sync in the phone app: Settings -> Contacts." | Nothing was ever uploaded: switch it on in the app and grant the permission, then press the refresh icon. |
| "... cannot receive push requests right now" (409) | The server cannot ring this phone (no FCM token, or the phone reported it unregistered). Open the app so it re-registers, or probe the device on the Devices page. |
| "Push notifications are not set up on this server" (503) | The administrator has not configured Firebase (FCM). Contacts can still arrive if the phone uploads on its own schedule. |
| "Too many sync requests" (429) | At most 6 sync requests per device per hour. |
| "... has not finished syncing yet" after a minute | The phone is offline, Contacts sync is off in the app, or the permission was revoked. Open the app and check Settings -> Contacts. |
| A contact is missing | It has no valid phone number (not suggested), or it was added after the last sync. |
| Suggestions are slow to appear the first time | The contacts are loaded on first focus (a few thousand contacts take a moment). |

## For developers: manual checks

Server tests: `cd server && .venv/bin/pytest -q -p no:cacheprovider tests/contacts` (set `TEST_DATABASE_URL` to run them on
PostgreSQL or MariaDB), `node --test tests/web/js`. The doorbell test vectors for the `contacts` type are in
`docs/test-vectors-contacts.json` (`python server/tests/crypto/vectors_contacts.py` regenerates them; a test fails if the file
and the implementation diverge). A phone-less end-to-end check: pair a device in a temp server, upload with the signed
`POST /api/v1/device/contacts` (see `server/tests/contacts/conftest.py`), open the Messages page and type in the To field.
