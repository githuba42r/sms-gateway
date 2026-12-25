# Synced contacts

The gateway keeps a copy of your phone's address book, shows it on the **Contacts** page and in the recipient suggestions of the
Messages page, and lets you **add, edit and delete contacts in the web app**; the phone applies those changes to its own address book
(two-way sync). This page explains what is synced, where it is stored, who can see it, how web changes reach the phone, how to
forget it and what to check when it does not work. The HTTP details are in the
[Contacts section of api.md](api.md#contacts).

## What is synced

For every contact on the phone: its name, its phone numbers and their labels (mobile, home, work ...). Nothing else (no
photos, e-mail addresses or groups; the phone does not send notes: notes exist only on contacts you edit or create in the web, and are
sent to the phone as the contact's note). The phone copies the whole address book as a *snapshot*: each upload replaces
the previous one, so contacts you delete on the phone disappear from the server after the next completed sync. A sync that
is interrupted half way deletes nothing.

Numbers are normalised to E.164 (`+61412345678`) with the server's default region. Numbers that are not valid (short codes,
free text) are stored but never suggested.

## The Contacts page and two-way sync

`/contacts` ("Contacts" in the menu) lists every contact (all your phones plus the web-only ones), with search, an initials avatar,
the numbers and small status icons. Per contact: **send message** (opens the Messages page with the number filled in),
**open conversation**, **edit** and **delete**; **add contact** is at the top. Rules:

1. **A web change is a request to the phone.** Add / edit / delete in the web creates a *change* for the contact's phone and rings it
   (push `contacts_apply`). The phone applies it to its address book and reports back. The web shows the new version at once, with a
   status icon: *pending* (waiting for the phone: "saved to your phone the next time it is online"), *on phone*, *failed* (with the
   reason; "Allow contact editing in the app" when the phone has no WRITE_CONTACTS permission) or *web only*.
2. **Which phone.** An edit or delete goes to the phone the contact came from. A new contact has a phone select (default: the
   account's default device; only paired, connected phones are offered). With no phone (or "Web only") it stays on the server only,
   status *web only*.
3. **Delete means delete everywhere.** Deleting a phone contact in the web also deletes it from the phone's address book (the
   confirmation says so). Deleting a web-only contact removes it from the gateway only. If the phone refuses the delete, the contact
   reappears with status *failed*.
4. **The phone's next completed snapshot is the truth.** Until then the web edit is an optimistic overlay on the snapshot; a
   snapshot that arrives meanwhile never overwrites or removes a change that is still pending (or failed). Once a change is
   confirmed applied, the next snapshot started after that moment replaces the overlay (a contact you added in the web then appears
   as the phone's own contact, with the phone's data).
5. **Lost or late phones.** The phone fetches its waiting changes when the push arrives and also whenever a heartbeat answer says
   `contacts_changes_pending`; changes are offered again until the phone answers. A change nobody answered within **30 days**
   expires and shows as failed ("expired"). Saving the contact again sends it again.
6. **Failures.** `failed`/`rejected` changes keep your version visible with the reason (`no_permission`, `not_found`, `expired`, ...).
   A failed *add* can be retried by saving the contact again.
7. **Limits and checks.** Names up to 200 characters, notes up to 2000, up to 20 numbers per contact (each normalised to E.164 with
   the server's default region), up to 5000 web contacts per account. A number another contact already has is allowed; the form
   warns ("also on ...").
8. **Only you.** Administrators never see contacts (every contacts endpoint answers an administrator `403`). Writes are
   session-only (API tokens can read the merged list with scope `read` but cannot change contacts), CSRF-protected, rate limited
   and audited with counts only (`contacts.create|update|delete|apply`).

Removing a phone, forgetting its synced contacts or deleting the account removes the changes queued for it; contacts that were
created in the web stay as *web only*.

## Where it is stored

On the server, in its database, **encrypted at rest** with the server's master key (the same envelope encryption as message
bodies; the row id is bound into the ciphertext). Numbers also get a per-account keyed hash so they can be matched without
decrypting (the duplicate warning uses it). Web contacts (`web_contacts`) and the change queue (`contact_changes`) are encrypted the same way. Contacts are never written to logs. The browser keeps them **in page memory only**: they are loaded when you first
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
pairing, about once a day, when the server rings the "sync contacts" push, and **within about a minute of a change to the phone's
contacts, even when the app is closed** (Android content-URI trigger; uploads are spaced at least 60 s apart, at most 8 an hour, with
one trailing upload so the last edit always arrives; the server's limit is 12 snapshots an hour). Each completed snapshot refreshes open
web pages. A phone that is offline uploads when it is back online; Android may batch the trigger in Doze or battery saver. If permission
is denied or revoked nothing is uploaded and the app does not nag.

On the **Devices** page each device card has a **Sync contacts from <device>** icon button. It asks that phone to sync now and
shows the last sync ("Last synced <time> - N contacts") on the card. The card also has the **Forget synced contacts** button
(confirmation panel, see above). Messages for `202` (asked), `409` (phone offline or the push is not configured), `503`
and `429` appear next to the card's button.

### Periodic refresh by the server

The server keeps the last synced copy (encrypted) and serves it to the web app and the browser extension. To keep that copy
fresh it rings the same "sync contacts" push by itself when a phone's last **completed** sync is older than
`CONTACTS_REFRESH_S` (default `21600` = 6 hours; `0` switches it off; see docs/self-hosting.md). Rules:

- only phones that have completed a contacts sync before (a phone without the permission is never asked), that are active
  (not blocked, unreachable, unregistered or removed), whose owner is active and that the server can push to;
- at most one ring per interval per phone, and none while one is outstanding: after a ring (also a **Sync contacts** press on
  the Devices page) the next one comes an interval later at the earliest, unless the phone completes a sync first, which
  restarts the interval. An upload that is under way is not interrupted;
- a fixed per-phone delay of up to a tenth of the interval (at most 30 minutes) spreads phones that synced at the same time;
  at most 25 phones are asked per minute;
- **Forget synced contacts** stops it for that phone until it syncs again;
- the log line is `contacts refresh: due=<n> rang=<n> failed=<n>` (counts only, plus the doorbell's usual
  `doorbell: device=<id> type=contacts` line); never a name or a number.

When a sync completes, open web pages and a signed-in browser extension get the `contacts.synced` live event and re-read the
contacts (the extension's stream receives only `contacts.synced` and `contacts.changed`, see docs/api.md).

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

## Device protocol for the phone (Android task)

Everything below is device-authenticated (the same signed requests as `POST /api/v1/device/contacts`); the exact bodies are in
[api.md](api.md#get-apiv1devicecontactschanges) and the example bodies and the doorbell vector in `docs/test-vectors-contacts-apply.json`.

1. **Doorbell** `contacts_apply` (sealed like every doorbell; older apps ignore unknown types). On it, run the apply loop below.
   Also run it when a heartbeat answer has `contacts_changes_pending: true` and (cheaply) after each snapshot upload.
2. `GET /api/v1/device/contacts/changes?limit=100[&cursor=<next_cursor>]` -> `changes[]`, each with `id`, `op`
   (`add|update|delete`), `key` (the phone's contact lookup key; null for `add`), `client_id` (server id of a new contact),
   `name`, `numbers[{number,label}]`, `notes`.
   - `add`: insert a new raw contact (name, the numbers with labels, the note); report `applied` with `new_lookup_key` = the lookup
     key of the created contact (the same value the snapshot upload sends as the contact `id`).
   - `update`: find the contact by `key`; replace its name, phone numbers and note with the given values (leave other data, such as
     e-mail addresses and photos, alone); report `applied`. Contact gone: `failed` / `not_found`.
   - `delete`: delete the contact by `key`; already gone counts as `applied`.
3. `POST /api/v1/device/contacts/changes/result` with one entry per change handled (batch up to 100). Without the WRITE_CONTACTS
   permission report every change `rejected` / `no_permission` (do not keep it queued). Another failure: `failed` / `error`.
   Changes are **idempotent by id**: the server offers an unanswered change again, so after a crash simply run the loop again and
   check by `key`/`client_id` before inserting; a repeated answer is accepted.
4. After applying, upload a fresh snapshot (the server then drops the applied changes). The snapshot upload is unchanged.
5. The permission is optional and asked for only when the user first uses contact editing; reading (READ_CONTACTS) keeps working
   without it.

### Android (Task 59)

The Android app implements the protocol above: optional permission `WRITE_CONTACTS` ("Allow contact editing" in Setup; it also needs
`READ_CONTACTS`), a unique `contacts-apply` job queued by the `contacts_apply` doorbell, `contacts_changes_pending` in the heartbeat answer
and an app start, per-change results with an apply ledger (idempotent by change id), and a snapshot upload after anything was applied.
Web-created contacts are saved in the phone's local, unsynced account, marked with the server's `client_id`. Details, limits and the
manual check are in [android.md](android.md#contact-edits-from-the-web-task-59).
