# Android app: manual steps and behaviour (Task 37)

This page supersedes the pairing and receive-and-send checklists in `docs/acceptance-phase1.md` wherever they differ
(confirm-before-pair, pairing by host + code, token rotation, phone-local limits). Kept in its own file so the web-UI
checklist can be edited independently.

## Pair by QR (with the confirmation screen)

1. Web UI (a **user** account, not the administrator), **Devices**, **Pair a new device**: a QR code appears. Push (Firebase) must be
   set up on the server first, otherwise pairing stops with "This server has no push (Firebase) setup yet".
2. App, "Scan QR code". Accept the phone-permission prompt (SIM numbers; declining registers the phone with no numbers).
3. Scan. **Nothing has changed on the phone yet.** A dialog shows the server **host** exactly as the phone will use it
   (international names appear as punycode, `xn--...`), the Firebase **project id**, and "This server will be able to send SMS
   from this phone".
4. Check the host is your server. **Cancel** leaves the phone exactly as it was (an existing pairing is not touched).
   **Pair** wipes any old pairing, creates the device key, gets an FCM token and registers.
5. A server address that is not `https://host[:port]` (user name, query, fragment, `..`, sub-path, http, malformed) is
   refused with "The server address ..." before any key or token is created. Redirects are never followed.
6. The phone stores the address normalised (lowercase host, `:443` dropped, international names as punycode) and compares the
   address inside every doorbell the same way, so a server whose `PUBLIC_URL` is written `https://SMS.Example.com:443/` works.
7. **Private-CA servers cannot pair.** The app trusts only the system certificate store (user-installed CA certificates are not
   trusted), so a self-hosted server must use a certificate from a public CA (for example Let's Encrypt). A server with a
   private or self-signed certificate fails with "Cannot reach the server".

### The short QR (Task 47)

The QR now carries only the server address and the one-time code: `https://<host>[:port]/pair#code=<CODE>`. The code is in the
URL **fragment**, so it is never sent to or logged by a server or proxy. The phone accepts exactly that shape: https only, the path
exactly `/pair` (no trailing slash), no user name, query or extra fragment parameters, `code=` followed by 8 letters or digits
(case-insensitive; the text may be at most 300 characters). Anything else (http, `javascript:`, other schemes, extra path, a longer
or shorter code) is refused with "That QR code is not a pairing code" and nothing is fetched. The code is never written to the log
or into an error message.
A valid short QR then runs the **host and code flow below** (public bootstrap fetch, the server's own address must equal the QR host,
the same confirmation dialog with host and Firebase project, the same rate-limit messages). The **old full JSON QR** (`{"v":1,...}`)
is still accepted: it goes through the same confirmation dialog with no bootstrap fetch.

## Pair by host and code (no QR)

1. App, "Pair with host and code". Enter **Server host**, the host name (for example `sms.example.com`, optionally `:port`)
   and the **8-character code** from the web UI. A pasted full address works too (Task 51): `https://sms.example.com/pair#code=...`
   or `https://sms.example.com:8443/devices` becomes `sms.example.com` / `sms.example.com:8443` (scheme, path, query, fragment
   and surrounding spaces are dropped). `http://...` is refused with "The server must use https", never silently upgraded; other
   schemes, a user name (`user@host`), backslashes and spaces inside the host stay refused. An international host name is shown
   as punycode in the confirmation dialog.
2. The phone does `GET https://<host>/api/v1/device/bootstrap` (public, TLS), checks that the server's own address equals the
   host you typed, then shows the same confirmation dialog (host and Firebase project). Confirm to register with the code.
3. Too many attempts gives "Too many attempts. Try again in about N minute(s)" (HTTP 429, honouring `Retry-After`).
4. The old "paste pairing JSON" box is gone from the app.

## Default Firebase project (build time, never committed)

A build can carry a default Firebase client configuration used when a pairing carries no `fcm` block. Put it in the
**gitignored** `android/local.properties` (or pass `-Psmsgw.defaultFcm=...`) as one line of JSON:

    smsgw.defaultFcm={"projectId":"...","applicationId":"1:...:android:...","apiKey":"...","gcmSenderId":"..."}

Empty or absent means no default: pairing then fails with "This server has no push (Firebase) setup" unless the server's
pairing data includes `fcm`. A server-supplied `fcm` block always overrides the default. Never commit these values.

## FCM token rotation

Firebase never calls `onNewToken` for a named Firebase app, so the app checks itself. The registered token is stored with the
pairing. On every app start, after every send-worker run (as its own unique work `fcm-token-sync`, so it never delays sending), on
every heartbeat and on `onNewToken` (kept as a bonus) the app compares the live token with the stored one and, if different, calls the
signed `PUT /api/v1/device/fcm-token`. The stored value changes only after a 2xx (one write of the pairing record), so a failure is
simply repeated: network or 5xx/429 retries through `fcm-token-sync` with exponential backoff; 401 raises the "server rejected this
phone" notice (check the phone's clock first). A token the server refused (other 4xx) is not sent again until Firebase gives a new
one, and a stored non-https server address is never retried. To test: Settings, Apps, SMS Gateway,
Storage, clear nothing; instead in the web UI watch the device's `device.fcm_token.update` audit entry after you reinstall
Google Play services data or wait for Google to rotate the token.

## Backup, transfer and a lost key (encrypted storage, Task 40)

The app is excluded from cloud backup and from device-to-device transfer (`dataExtractionRules`, `fullBackupContent`,
`allowBackup=false`).

The pairing (`gw_pairing_v2`) and the sending limits (`gw_limits_v2`) are separate encrypted stores, **each with its own Keystore
master key** (`gw_pairing_mk`, `gw_limits_mk`). The pairing is saved as one record in one write, so a reader never sees a half-saved
pairing and a failed save keeps the old one.

- A store is reset **only** when its data can never be read again (the keyset or a value fails authentication, garbage keyset bytes,
  a permanently invalidated or unrecoverable key). Only that store's file and key are deleted. A pairing reset shows "This phone's
  pairing was reset ..." on the pair screen (remove the old device in the web UI, then pair again) and drops pending reports and
  queued work; it never touches the limits. A limits reset shows "Your sending limits were reset to the defaults ..."; it never
  touches the pairing.
- Any other failure (Keystore busy after boot, binder errors, the phone not unlocked yet since boot) makes the store
  **unavailable** for a while (retried at most every 30 s): nothing is deleted, the pair screen says so, pairing is refused, and
  sending is refused (limits cannot be read).
- Upgrade from older builds: the old files `gw_pairing` / `gw_limits` (shared default master key) are read once and copied into the
  new stores; the old file is deleted only after the copy is complete, and the old shared key is never deleted by the migration.
- Release builds (Task 69): the corruption check recognises Tink's `InvalidProtocolBufferException` by class, and
  `proguard-rules.pro` keeps that name (and every exception class name) through R8. Before this, R8 renamed it and a corrupted
  keyset in a release build left the store "unavailable" forever instead of resetting it. A unit test pins the keep rule.
- Nothing slow on the main thread (Task 69): the first open of the encrypted stores, pairing (key generation, signing, the store
  write), unpairing and the work look-ups behind "Send heartbeat now", the MMS switch and pairing run in the background. The app
  shows "Opening…" for a moment at start while the stores open.

Why this changed: older builds used ONE shared master key for both stores and deleted it on any error. Resetting one store therefore
made the other unreadable on the next cold start, which reset it and deleted the key again: after one corruption **every** app start
(for example every `adb install -r`) unpaired the phone. See `.superpowers/sdd/2026-12-24-sms-gateway-phase1/task-40-report.md`.

## The device key (StrongBox) and a phone that cannot make one

The device key is an EC P-256 key in the Android Keystore, in StrongBox (Knox Vault on Samsung) when the phone has one (Android 9 and
newer), otherwise in the TEE. A StrongBox that is absent, busy or fails falls back to the TEE. On Android 8.0/8.1 StrongBox is never
asked for (the API does not exist there; asking crashed pairing before Task 69). Before the old pairing is wiped, a throwaway test
key is made and deleted: if the Keystore cannot make keys at all, pairing fails with "Could not create the device key" and the old
pairing is left exactly as it was.

## If registration succeeded but the phone could not save it

The app retries the save once. If it still fails, the error names the device id: delete that device in the web UI (Devices) and pair again.

## Maintenance note: androidx.security-crypto is end-of-life

`androidx.security:security-crypto` (EncryptedSharedPreferences, MasterKey) is deprecated and receives no more releases. The
secure stores are already behind the small `KeyValueStore` / `SecureBackend` interfaces (`SecureKv`, `EncryptedPrefsKv`). Plan: before the app is
distributed beyond the owner, replace `EncryptedPrefsKv` with a store of the same interface backed by an AES-256-GCM key kept in
AndroidKeyStore (non-extractable, encrypting a JSON blob in a private file or DataStore), migrating by reading the old file once
and deleting it; Tink's `AndroidKeysetManager` is the alternative. Nothing else in the app needs to change.

## Release build

`./gradlew assembleRelease` and `./gradlew bundleRelease` run `checkReleaseHasNoDebugCode` (also part of `./gradlew check`), which
fails the build if a release APK or AAB mentions the debug-only probes (`DebugDoorbellReceiver`, `DebugFcmProbe*`,
`DebugHeartbeatReceiver`, `GwProbe`). R8 minification is enabled for release with keep rules in
`android/app/proguard-rules.pro`. Release builds strip `Log.d` and `Log.v` calls (info, warning and error lines stay; none carries
message content). Debug-only diagnostics such as `contact created account=<category>` are therefore visible in debug builds only.

## Navigation: main screen and settings pages (Task 44)

Once paired, the app opens on a deliberately small **main screen**; everything else is behind the hamburger (**Menu**) in the
top bar, which opens a drawer of settings pages. Each page is its own screen with a back arrow; Android Back also returns.
The open page survives rotation and process death. Before pairing, the pairing screens (scan QR, host and code, confirm) are unchanged.

**Main screen** shows only:
- **Connection**: *Last check-in OK* (the last heartbeat succeeded and is not older than two intervals plus 15 minutes), *Not connected*
  (no heartbeat yet, a network or server error, or too old) or *Pairing needs attention* (the server answered 401, or secure storage
  is unavailable, or the pairing was reset).
- **Last message**: direction (Sent or Received), a short status (sent: sending, sent to the network, delivered, failed; received:
  waiting to upload, uploaded to your server, not uploaded) and the time, relative and absolute; "No messages yet" if none.
- **Last ping**: when the server last accepted a heartbeat (relative and absolute); "Never" if none. Failed attempts do not move it.
- One compact red banner when something needs action (pairing invalid / check the clock, storage unavailable, pairing reset,
  limits storage unavailable or reset, received texts dropped because the upload queue was full). Only the most important one shows.

**Menu pages** (the list is data in `ui/SettingsNav.kt`; contacts status lives on the Heartbeat page, no extra page):
1. **Setup checklist**: permissions and battery, as before.
2. **Heartbeat and status**: interval, Send heartbeat now, last result, battery / network / charging, what the server was last told, reported SIMs.
3. **Messages and history** (Task 17): received texts waiting / uploaded, refused and dropped notices, and **Upload existing messages**
   (7 / 30 / 90 days / all, progress, Cancel).
4. **Sending limits**: the phone-local limits, usage and last refused job.
5. **Server and pairing**: host, account, server URL (read only), **Ping and verify**, and **Unpair** (with its confirmation).
6. **About and diagnostics**: app version (with `-rc.N`), build type, privacy notes, where the docs are, last doorbell, last job, last error. No secrets.

**Ping and verify** runs a push-token sync and a heartbeat right now and shows four checks, each Pass / Fail / Not checked with a hint:
server reachable; this phone is still paired (the signed heartbeat is accepted); phone clock correct (compared with the server's
`server_time`, within 5 minutes); push token in sync. A 401 is reported as "not paired" with the clock as the first thing to check,
because clock skew also causes 401. The button never unpairs or wipes anything. The page shows no account name because the server does not
send one to the phone (register returns only the device id and keys); showing it would need the server to add e.g. a masked `account` to the register and heartbeat responses.

## Receiving and sending (what the phone does, and what you will see)

The doorbell is an encrypted FCM data message (sender id must equal the paired project's, otherwise it is dropped). A valid one is
remembered (de-duplicated by `push_id`) only **after** the send work was queued, so a server retry of a doorbell that could not be
queued is still honoured. The worker pulls signed jobs (at most 5 per run), verifies the manifest signature over the exact body
bytes, and sends with the SIM named by `sim_subscription_id` (an id that is not an active subscription of this phone fails the job
with `invalid_subscription`).

### Job outcomes you can see in the web UI (`reason` of a failed job)

| reason | meaning | SMS sent? |
|---|---|---|
| `lease_too_short` | less than 10 s of the 120 s lease was left when the phone got the job, measured on the **server's** clock (response `Date` plus elapsed time), so a wrong phone clock cannot cause it. | no, definitely |
| `limit_exceeded` | refused by this phone's own limits (below). Phone shows which one. | no, definitely |
| `invalid_subscription` | the requested SIM is not an active SIM of this phone. | no |
| `permission_denied` | SMS permission missing. | no |
| `invalid_number`, `empty_text` | rejected before sending. | no |
| `delivery_failed` | the carrier's delivery report (status report TP-ST >= 0x40) said the message could not be delivered. | sent, not delivered |
| `generic_failure`, `radio_off`, `no_service`, `carrier_limit_exceeded`, ... | the telephony stack refused (carrier-side limit is `carrier_limit_exceeded`, deliberately different from the phone-local `limit_exceeded`). | no / partly |
| `storage_failed` | the phone could not write its durable at-most-once marker, so it did not send. | no |

Delivery reports: TP-ST below 0x20 is delivered, 0x20 to 0x3F means the carrier is still trying (ignored, no state change), 0x40 and
above is a permanent failure.

### A phone that restarts or is killed mid-send: `unknown`

Before calling SmsManager the phone writes a durable marker stamped with the process run. If the process dies afterwards, the next
run finds a marker of a **dead** run: the SMS may or may not have left, so the phone never re-sends it and reports **nothing**. The server's
expire sweep turns the lapsed lease into **`unknown`** within 120 s ("may or may not have been sent"). You decide whether to resend;
the phone will not. Markers of the *current* process run belong to a live worker and are left alone.

### Phone-local limits (Menu, Sending limits)

Counted on the phone in its encrypted store; **the server cannot read or change them**. Defaults: 60 sends per hour and 300 per day
(sliding windows, configurable 1 to 1000 and 1 to 5000), at most **12 SMS parts** per message (fixed; emoji and non-Latin text need
more parts: an emoji message holds about 67 characters per part), premium-rate and shared-cost prefixes blocked (+1 900, +44 9, +61 19, Spain +34 803/806/807 and
+34 901-907, Germany +49 900/137/180, Netherlands +31 900/906/909, Inmarsat +870 and others; Spanish freephone +34 800 / +34 900 is
not blocked; the list is the resource `res/raw/premium_prefixes.txt`) and an optional "Only numbers in my SIM's country" switch (off by
default; if the SIM's country is unknown while it is on, sends are refused). A refused job is reported `failed:limit_exceeded`; the app
shows the reason ("hourly limit reached", "premium-rate or shared-cost number", ...) and when. A refused attempt does not use quota.
To lift a limit deliberately, change it in Settings and tap Save limits.

### SMS permission, permanent denial and "restricted settings"

If you denied SMS permission and Android no longer shows the dialog, the app shows **Open App info** (opens this app's system page).
On Android 13 and newer, an app installed from a file (not the Play Store) **may** be blocked from SMS permission until you open App
info, tap the three-dot menu (top right) and choose **Allow restricted settings** (you may be asked for your screen lock; Android 15 is
stricter); then return and tap Allow sending SMS. The app shows this hint only after the permission was refused once, on Android 13 and
newer; if the menu item is missing, nothing is blocked.

### Unpair

Unpair is refused while secure storage cannot be opened (the same "Secure storage on this phone is not available right now" message
pairing uses, shown under the Unpair button): nothing is changed, so the phone never ends up with a saved pairing but no device key.
The device key is deleted only once the pairing is gone. Try again in a minute.

#### Hardware id: pairing again updates the same device (Task 47)

At registration the phone sends `hardware_id` = SHA-256 (64 lowercase hex) of `"smsgw-hw-v1:" + ANDROID_ID`. The server uses it to
**re-pair the same phone in place** (same device row, name and history; new keys) instead of adding a duplicate; the phone then
shows "Re-paired existing device". It is not a secret and is never logged or shown. If `ANDROID_ID` is missing, empty or the
broken `9774d56d682e549c`, a random 32-byte install id is generated once and hashed instead; it lives in its own encrypted,
non-backed-up store that a pairing wipe keeps but an **uninstall removes** (a reinstall then looks like a new device). A phone
paired before this version has no hardware id on its server row: installing this version does not change that pairing, and it
re-pairs as a new row once (delete the old row in the web UI).

#### Account row

The Server and pairing page shows the owner account as **`email (username)`** (Task 51), or the **account id** when the account
has no email. It comes from `GET /api/v1/device/account` (a signed device call through the same client and the same 401 handler as
every other call, so `device_unknown` / `device_revoked` wipes as usual). The phone asks after every accepted heartbeat when the
account is unknown or older than 24 hours, which covers "right after pairing" (the heartbeat that follows it) and app start. The
answer is personal data, so it is cached only inside the encrypted pairing blob (one write, for the paired device only) and goes
with every wipe and re-pair; it is never logged (log lines say `account not refreshed: <code>`). While it is unknown, or when the
call fails (network, 5xx, 429, an older server without the endpoint, a malformed answer), the row keeps the cached account or
falls back to the masked `account.display` (for example `ph...@aspedia.net`) from the register and heartbeat replies. A server
that sends neither keeps the text "Not shared with the phone by the server".

#### The server removes the phone: unpair push and "device removed"

* **Unpair push.** Removing a device in the web UI first rings a doorbell of type `unpair` (same sealing, `server_url` and de-dup
  checks as any doorbell; another server's or an unauthenticated one is ignored). It is accepted only with the push id the server
  uses for it, `unpair-<random>` (Task 69): a ring under any other push id, such as a job id, never wipes the pairing. A valid one wipes the local pairing (pairing, job
  ledger, queued work, FCM token state; the sending limits are kept) and the unpaired screen says
  "This phone was removed from the server". A retry finds nothing paired and is ignored.
* **Device gone.** One shared handler covers every signed call (heartbeat, job pull, report, FCM token update, and later the contacts
  upload). Exactly an HTTP 401 whose JSON body has `"error"` equal to `device_unknown` or `device_revoked`, received over the
  validated https connection to the paired server (redirects are never followed), does the same wipe. Ping and verify then reports
  "This phone was removed from the server".
* **Safety rule: never wipe on anything else.** A generic 401 (`device authentication failed`, which includes a wrong phone clock),
  403, 429, 5xx, a network error, a malformed or oversized body, or a body that merely contains those words never wipes. The wipe
  only applies if the phone is still paired to the device that made the call, and several calls seeing it at once wipe once.

Every wipe (Unpair, pairing again, a failed pairing, the server removing the phone, a pairing-store reset) forgets the same list
(one `PairingDataWiper`): the job ledger including reports still waiting, the contacts sync state, the inbound outbox, its ledger
and history progress, and the plain paired-device id; it also cancels queued work, so nothing is ever sent to a newly paired
server on behalf of the old one. (Limit counters are kept.)

**Wipe order (Task 51).** The wipe runs to the end even when the code that started it is cancelled: a 401 `device_unknown` is
usually seen inside a WorkManager worker (an upload, a heartbeat), and cancelling the queued work cancels that very worker. Before
this fix the wipe stopped there, so the phone kept showing "paired" after the device was removed on the web. Now:
1. the pairing store is cleared first (one write: from here on the phone is unpaired), then the device key is deleted from the
   Keystore (a Keystore error no longer stops the rest), then the ledger, contacts state and inbound outbox are forgotten;
2. the FCM token is deleted and the named Firebase app released, bounded to a few seconds (a dead network cannot hang it);
3. the queued work is cancelled **last**.
The server-removal path (unpair push on the FCM thread, or a worker's 401) does only step 1 in place (milliseconds) and runs steps 2
and 3 in the background under the same pairing lock; if you pair again before they run, they are skipped (the new pairing's own
wipe already did them). Unpair from the app also finishes when you leave the screen mid-wipe. After a removal nothing is recorded
into the freshly cleared state (no "rejected" heartbeat result). The permission-asked memory and the secure-storage reset notices
survive a wipe (they are about this phone, not the pairing).

### Manual checks for Task 37B

1. Phone clock deliberately 3 minutes fast (turn off automatic time): a queued message is still sent and not reported `lease_too_short`.
2. Lower "Max sends per hour" to 1, send two messages: the second fails `limit_exceeded`, and the app says "hourly limit reached".
3. Queue a message to a number starting `+1900...` (use a number you control only if you turn the premium block off; with it on it must fail `limit_exceeded` without any SMS leaving the phone).
4. Force-stop the app in the middle of a send (large multi-part message): afterwards the job ends `unknown` on the server within about 2 minutes, and the phone does not resend it.
5. Send to a number that is switched off or invalid at the carrier: the job ends `delivered` only with a real delivery report; a permanent-failure report shows `failed` with `delivery_failed`.

## Heartbeat, probe, settings and setup checklist (Task 18)

### Heartbeat and its interval

The phone reports to the server with `POST /api/v1/device/heartbeat` (signed with the device key, like every device call). Each run
does, in this order: (1) compares the live FCM token with the registered one and updates the server if it changed, (2) flushes pending
job reports, (3) sends the heartbeat, (4) records the result for the Settings screen. The body carries `battery` (0 to 100, omitted if
unreadable), `network` (`wifi`, `cellular`, `ethernet` or `none`), `app_version` (the version shown at the bottom of the app, for
example `0.1.1-rc.12`), `unrestricted_battery`, `interval_s` and `sims`. The SIM list is sent only when the Phone permission is granted;
without it `sims` is omitted so the server keeps the SIMs it already has. "Charging" is shown on the phone only.

Schedule: periodic unique work `heartbeat` plus one-time expedited work `heartbeat-now` (on a doorbell `ping`, when the app starts, right
after pairing and when you press **Send heartbeat now**). The interval is the **phone's** setting (Settings, "How often to check in":
15 min, 30 min, 1 h (default), 3 h, 6 h, 24 h). Android's background scheduler cannot go below 15 minutes, so the setting is clamped
to 900 to 86400 seconds; exact alarms are not used, so Android may run a check-in a little late while the phone is dozing. The
interval the server replies with is ignored. Errors: network or 5xx retry with backoff (at most 6 attempts per run), 429 waits for
the server's `Retry-After` (30 s to 1 h), 401 is shown as "The server rejected this phone" and is not retried (check the phone's date
and time, then the Devices page), other 4xx are shown and not retried.

The main screen's connection line says **Last check-in OK** (not "Connected", Task 51) while the last heartbeat the server accepted
is within two intervals plus 15 minutes: with a 24 h interval that is a long window, so it states what is known. **Ping and verify**
runs the token sync once (the heartbeat reuses its answer) and judges the phone clock from the server's `Date` header even when the
server refused the phone with a 401, so a wrong clock is named instead of "not checked".

**Start-up (Task 51).** Opening the encrypted store, restoring the named Firebase app and the WorkManager look-ups no longer run on
the main thread in `Application.onCreate`; they run on a background thread. A cold start for an incoming SMS does not wait for it (the
receiver has its own thread); a cold start for an FCM doorbell waits for it, at most 8 s.

### Ping (Probe)

The Probe button on the web Devices page sends an FCM `ping`. The phone answers by running `heartbeat-now` immediately. Expect the
status to turn **online** and Battery, Network and App version to fill in within about 15 seconds of pressing Probe (the server waits 60
seconds before it calls the phone unreachable). If a probe is already being answered, one more heartbeat follows so a probe that
arrives mid-run is never missed.

### Setup checklist

Menu, **Setup checklist** (it also opens once by itself after pairing). Rows, each with a live status and one action:
Send SMS, Receive SMS (Task 17), Phone and SIM information ("needed to report your SIM numbers to your server"), Notifications (Android 13+), Battery
"Unrestricted" (opens App info; go to Battery and choose Unrestricted; the app does not use the one-tap battery prompt), and guidance
for **restricted settings**; the Notifications row also explains that it shows sign-in requests (without it, a request appears when
you open the app, see "Phone sign-in approval"); optional rows (never blocking "All set"): Contacts, Read existing messages (also what MMS receive needs) and Early MMS notice (`RECEIVE_MMS`). A permission denied twice (or with "don't ask again") shows **Open App info**. When everything is done the
screen says "All set".

Restricted settings (sideloaded app, Android 13+): App info, three-dot menu (top right), **Allow restricted settings**, then allow the
permission. On Android 15 the menu item can be missing or greyed out while Enhanced Confirmation is active for the app that installed
this one (a browser or file manager); open that installer app's App info, allow restricted settings or turn Enhanced Confirmation off
there, then return. If the menu item is missing on Android 13 or 14 the block is not active.

### Contacts sync (Task 42)

**What is synced.** If (and only if) the Android **Contacts** permission (`READ_CONTACTS`) is granted, the phone uploads a *snapshot* of
its address book to **your own paired server**: for every contact that has at least one phone number, its display name, its numbers
and their labels (mobile, home, work, other, or your custom label). Nothing else: no photos, e-mail addresses, notes, groups or
accounts. Contacts without a number are skipped, a contact keeps at most 20 numbers (identical numbers are sent once, numbers over 40
characters are skipped), names are cut at 200 characters, and at most 20 000 contacts are sent (in contact-id order; the status line
then says "first 20,000 only"). The contact's id on the server is its Android *lookup key* (it survives re-sync and aggregation; a key
longer than 128 characters is replaced by a hash of it).

**There is no on/off switch in the app.** The permission is the switch. It is requested in **Menu, Setup checklist, Contacts**
("Needed to let you pick recipients in the web app. Your contacts are uploaded ONLY to your own server."). The row is optional: it never
stops the checklist saying "All set" and the app never asks again by itself. If you refuse, nothing is uploaded and the row says
**Not allowed** (with **Open App info** when Android will no longer show the dialog).

**When it syncs.**
- right after pairing, if the permission is already granted, and the moment you grant it later;
- about every 24 hours (WorkManager periodic work, 2 hour flex, only with a network connection and a battery that is not low);
- when you press **Sync contacts** on the web Devices page (the server rings the phone with a `contacts` push);
- **near real time**, a few seconds to about a minute after the phone's address book changes, even when the app is closed or swiped
  away (see below), and only if it really changed: the phone keeps a SHA-256 of the last snapshot the server accepted (`ct_hash`,
  never names or numbers) and skips an identical one (sync adapters touch the address book all day without changing it; Task 51).
  The daily run, the web button and the app button always upload;
- when you press **Sync contacts now** on the app's Heartbeat and status page, which also shows the last result:
  "Contacts: synced 1,234 · 2 hours ago", "Not allowed" (denied or revoked) or "Off: permission not granted".

**Near-real-time publishing (Task 76).** A WorkManager job, unique `contacts-sync-trigger`, is armed with content-URI triggers on the
contacts provider (contacts, raw contacts and data, descendants included; 4 s quiet period, at most 30 s of delay under a steady stream
of changes) and needs a network connection. It is one-shot per fire: when it runs it queues the existing if-changed upload and arms
itself again (`ContactsTriggerWorker`). It is armed at app start, after pairing and when the permission is granted, and cancelled
wherever the daily job is (permission revoked, unpaired, device removed, wipe: `contacts-sync-trigger` and `contacts-sync-trailing`
are in `WorkNames.all`). While the app is open an in-process observer (5 s debounce) does the same job faster; both go through the
same throttle, so they never double-upload. Throttle: the server accepts 12 new snapshots per device per hour, so event-driven uploads
are at least 60 s apart and at most 8 per hour; an edit that arrives too early is not dropped, one delayed `contacts-sync-trailing`
run uploads the book as it is then, so the last edit of a burst always arrives. A 429 still waits for the server's Retry-After.
The server announces each completed snapshot (`contacts.synced`), so open web pages refresh by themselves.
*Offline:* the change is noticed when the network returns (the trigger work waits for the connection). *Permission revoked:* the
trigger is cancelled and nothing is read or uploaded. *Battery:* the trigger is a system job (no foreground service, no wake lock, no
notification); Android batches content-URI triggers and may delay them in Doze or with battery restrictions, so "about a minute" is
typical, not guaranteed. The Setup checklist reason for the Contacts row says "changes on this phone reach it within about a minute".

Each upload replaces the previous one on the server (contacts you deleted on the phone disappear after the next sync). The upload is
signed with the phone's device key like every other call, in pages of at most 500 contacts and 1 MB. A busy server (HTTP 429) is
honoured: the phone waits for the server's Retry-After. A network or server error, and a 409 `conflict` (another upload of this phone
still in flight), is retried with backoff; a server refusal (for example HTTP 422) stops that run and is shown on the status line
instead of looping.

**How to stop it.** Take the permission away: Android Settings, Apps, SMS Gateway, Permissions, Contacts, Don't allow (or use the
Setup checklist row's **Open App info**). The phone stops its schedule at once, shows the row as **Not allowed** and uploads nothing
more. Unpairing also stops everything and clears the phone's sync state.

**How to forget what is already on the server.** In the web app use **Forget synced contacts** (Devices page, per device, or the
Messages page for all devices); unpairing the device deletes its contacts too. See [contacts.md](contacts.md). The phone's own address
book is never changed.

**Privacy.** Contact data leaves the phone only to the paired server, over the same HTTPS connection and device signature as the
other calls, and only while the permission is granted. The app keeps no copy: it stores only the time, the count, whether the list
was cut and a short error code of the last run (never a name, number, label or contact id), and the app never writes contact data to
the log. Backups stay off (`allowBackup=false`).

**Doorbell.** The `contacts` push type is accepted like `send`, `sync` and `ping` (same decryption, server URL and de-duplication
checks). Without the permission it does nothing. Test vector: `docs/test-vectors-contacts.json`.

**Manual check (after granting the permission):** open Menu, Heartbeat and status, press **Sync contacts now**; the status line
becomes "Contacts: synced N · just now"; the web Devices page shows "Last synced ... N contacts".

### Contact edits from the web (Task 59)

**What it does.** Contacts you add, edit or delete on the web Contacts page are applied to this phone's address book (the choice "I want
the contacts to update the phone contacts also"). The phone fetches the waiting edits over the signed device API, applies each one,
tells the server what happened, and then, if the Contacts permission is granted, uploads a fresh contacts snapshot so the web page
and the phone agree.

**Permission.** A second optional permission, **Allow contact editing** (`WRITE_CONTACTS`), has its own row in the Setup checklist, with
the same pattern as Contacts: offered once, never nagged, never blocks "All set", and after Android stops asking the row points to App
info. It needs the **Contacts** permission (`READ_CONTACTS`) too, because finding a contact to change needs read access. Without
both, every edit is answered `rejected` / `no_permission` (the web page then says "Allow contact editing in the app") and nothing is
queued or applied later. There is no extra "restricted settings" guidance for this row (the existing guidance covers the SMS rows only).

**When it runs.** One unique background job, `contacts-apply` (network required, expedited when Android allows, exponential backoff),
queued by: the `contacts_apply` doorbell (same decryption, server check and de-duplication as every doorbell), a heartbeat answer with
`contacts_changes_pending: true` (so a missed push is caught within one heartbeat period), and an app start (at most every 10 minutes).
A request while a run is active appends exactly one follow-up. A run handles at most 500 changes; the rest go in a follow-up run.

**How edits are applied** (`ContactsApplyRunner`, `ContactOpBuilder`, `AndroidContactsBook`; one atomic ContentProviderOperation batch
per change):
- **add**: a new raw contact in the **local, unsynced "Phone" account** (inserted with null account type and name; Samsung's provider
  or Android 15+ may store it under their local "Phone" account instead), so a contact made in the web is
  never pushed into your Google account. It gets the name, every number with its label (unknown labels become custom labels) and
  the note, plus a marker (`SOURCE_ID = a42r:<server client id>`) and automatic aggregation switched off for it, so it never merges
  with, and a later delete never takes, one of your own contacts. The answer carries `new_lookup_key`, the lookup key of the created
  contact (the id the next snapshot uses). The marker is matched whatever account the provider stored the contact under, so a replayed
  add answers `applied` with the same key (or `failed` / `not_found` if you deleted that contact since) and never creates a second one.
- **Exact key only (Task 69).** Android's own lookup may return a *different* contact for a stale key (it falls back to name and
  raw-contact segments: a contact deleted and re-created with the same name, or merged with another). Before any update or delete the
  phone re-reads the found contact's own key and requires it to equal the requested key exactly; otherwise nothing is touched and the
  answer is `failed` / `stale_key` (the next snapshot gives the web page the current key). A delete by the `c<_ID>` fallback key
  (a contact without a lookup key) is refused, `rejected` / `unstable_key`, because that id can pass to another contact.
- **update**: the contact is found by its lookup key. Its name, **all** phone numbers and its note are replaced by the given values (an
  empty name or note removes the row); e-mail addresses, photos, addresses and everything else are left alone. Where the aggregate has
  several raw contacts, existing name and note rows are updated in place, and the new numbers go to the raw contact that holds the name.
  Contact gone: `failed` / `not_found`.
- **delete**: the raw contacts that the lookup key resolves to are deleted, and nothing else. Already gone counts as `applied`.
- Anything else the phone cannot do is `failed` (`bad_change`, `error`) or `rejected` (`unsupported_op`).

**Safe to repeat.** Each answer is first written to a small ledger (change id, state, reason code: no names, numbers, notes or lookup
keys), so after a crash or a lost answer the same change is answered again from the ledger and never applied twice. An add whose batch
ran but whose ledger write did not is found again by its marker before anything is inserted. Entries are dropped once the server has
the answer (and after 31 days, or beyond 1,000). Unpair, "device removed", re-pair and a storage reset clear the ledger and the status
with the rest of the contacts state; the shared device-removed handling is unchanged.

**What you see.** Menu, Heartbeat and status shows a line under the contacts sync line: `Contact edits: applied N · 2 h ago` (N counts
since pairing), `Off: permission not granted`, `Off: also allow Contacts in the Setup page`, `allowed, none yet` or the last error code.
Logs carry counts and codes only, never a name or number.

**Caveats.** If Android's own aggregation had already merged something into the contact before the snapshot, deleting it by that
lookup key deletes every raw contact the key names (that is the protocol's rule); contacts created by the app are protected from
merging as above. A contact whose lookup key changed since the snapshot (merged or split in the Contacts app) is `stale_key`, not
followed, and one that cannot be found is `not_found`.

**Manual check on a phone (use a throwaway contact only).**
1. Setup: allow Contacts and "Allow contact editing"; the row turns to done and "All set" is unchanged.
2. In the web Contacts page add "Zz Test One" with two numbers (mobile, work) and a note: within seconds it appears in the phone's
   Contacts app (under "Phone", not under Google) with both numbers and labels and the note; the web page shows it applied.
3. Edit its name and replace a number in the web: the phone shows the new name and exactly the new numbers.
4. Delete it in the web: it disappears on the phone. Check that no other contact changed.
5. Take "Allow contact editing" away, add a contact in the web: the web shows "Allow contact editing in the app"; nothing is added.
6. Airplane mode, edit in the web, then turn it off: the edit applies after the next heartbeat or app start.

### Received SMS: upload to your server, and history resync (Task 17)

**Not the default SMS app.** SMS Gateway never asks to become the default SMS app and does not need to. Android delivers the
`SMS_RECEIVED` broadcast to every app that holds **RECEIVE_SMS**, default or not; your normal messages app still receives, stores
and shows every text as before. SMS Gateway only *copies* each received text to **your own paired server**. MMS (pictures, group
chats) is covered in its own section below ("MMS (picture messages)").

**Permissions** (Menu, Setup checklist):
- **Receive SMS** (`RECEIVE_SMS`): needed for inbound. It counts towards "All set". Without it the receiver does nothing at all
  (no copy, no upload, no error). The rationale on the row: inbound texts are uploaded ONLY to your own server.
- **Read existing messages** (`READ_SMS`): optional, like Contacts. Only needed to upload messages that were already on the phone
  ("Upload existing messages" and the web **Resync** button). It never blocks "All set" and is not asked again after a refusal.
- Both are SMS permissions, so on Android 13+ a sideloaded app **may** need **Allow restricted settings** first (same steps as Send
  SMS above; Android 15 is stricter). A blocked Receive or Read SMS permission highlights the restricted-settings guidance.

**What happens when a text arrives.**
1. The manifest-declared `SmsReceiver` (exported, guarded by `BROADCAST_SMS` so only the telephony stack can deliver it) gets the
   broadcast. Multipart texts arrive as several PDUs; they are decoded (the platform's `SmsMessage` for text, sender and time; the
   app's own 3GPP decoder for the concatenation header and as a fallback) and joined in part order. Sender, body, the SMS
   timestamp (the service-centre time; the receive time if it is missing or implausible) and the subscription id are kept.
2. Inside `goAsync`, on a background thread, **before** the broadcast is finished, the message is written to the Room table
   `inbound_outbox` (database `gw_inbound.db`) with a deterministic idempotency key: SHA-256 of a versioned, length-prefixed
   `direction | sender | timestamp | body | subscription` (64 hex characters, sent as `device_msg_id`). A redelivered broadcast has
   the same key and is stored once.
3. Then the unique work `upload-inbound` is enqueued (network required, expedited when Android allows, exponential backoff).
   Not paired = nothing is stored.

**When secure storage is busy (Task 51).** Right after the first unlock (telephony then redelivers texts that arrived while the phone
was locked) the Keystore is often busy and the encrypted pairing store cannot be read for a moment. The message is still kept: the
non-secret paired device id is also stored in plain `gw_state` (written after every pairing, removed first on every wipe; an
existing pairing gets it at the next app start), and the receiver uses it whenever the pairing store is unreadable. Since Task 69
the receiver also uses the copy while the encrypted store has not been opened yet in this process, so a cold start after unlock does
not spend the broadcast's 10-second budget opening the Keystore. Once the store is open, a readable store always wins, so "readable and
not paired" still stores nothing. The upload itself waits until the store is readable again.

**Identical texts and multipart time (Task 51, decided).** The key contains the SMS timestamp, which has whole-second resolution.
Two texts with the same body from the same sender on the same subscription in the same second therefore have the same key and are
stored **once** (the second is treated as a redelivery); your messages app still has both. This is accepted: redeliveries are far
more common than such exact repeats, and the history upload collapses them the same way. The time of a multipart text is its
**first** part's timestamp, which is what Android stores as the provider's `date_sent`, so a later history upload derives the same
key and the server keeps one copy.

**Upload** (`POST /api/v1/device/messages`, signed like every device call): oldest first, at most 100 per batch, bodies up to 5000
characters, deleting from the outbox only the ids the server lists in `acked`. The server de-duplicates by `device_msg_id`, so every
resend (retry, crash, reboot) is harmless: delivery is at-least-once, storage exactly-once.
- 2xx: listed ids are acknowledged (content deleted). 409 with the error code `duplicate`: treated as success. Any other 409
  (the server never sends one here; a proxy might) keeps the messages, like another 4xx (Task 51).
- 422 `messages[i]`: that one message is **parked** (content deleted, counted, shown on the Messages page), the rest continue.
  A body over 5000 characters or an unusable sender is parked before sending.
- 413: the batch is halved; a single message that is still too large is parked.
- 429: waits for `Retry-After` (30 s to 1 h, default 2 min) with one delayed follow-up, never a hot loop. Until then a newly
  received text is stored but does not start an upload of its own (the delayed run takes it too).
- 5xx or no network: WorkManager retries with backoff, without an attempt limit (messages must not be lost).
- Other 4xx (403, 404): the run stops with the code shown; the messages stay and go with the next trigger (next text, app start, doorbell).
- 401 `device_unknown` / `device_revoked`: the shared "removed from the server" wipe (Task 47) runs, which also clears the outbox.
  Any other 401 (clock, signature): retried later, never a wipe.
The outbox survives process death and reboot (Room + WorkManager's own persisted queue; no boot receiver is needed).

**Outbox cap.** At most 5,000 waiting messages. Beyond that the **oldest** are dropped (never the new one: reception never blocks),
counted, and the main screen shows a banner "N received texts were not uploaded" until you dismiss it on the Messages page. The
texts themselves are still in your messages app and a history upload can bring them to the server later.

**What the phone keeps.** Content stays only in the outbox until acknowledged (or parked/dropped), then its row is deleted. The
database runs with `PRAGMA secure_delete = ON` (Task 51), so SQLite overwrites deleted content with zeros, also in the write-ahead
log, and a WAL checkpoint after each acknowledgement, park or wipe writes the zeroed pages back into the main file and truncates the
WAL. (Before this, deleted text could linger in SQLite's free pages; on a debuggable build `run-as` can read `gw_inbound.db`.) Flash
storage may still keep old blocks below the file system; that is the device's file-based encryption's job. A small content-free
ledger (`inbound_ledger`: key, time, status pending/acked/parked/dropped; finished entries pruned beyond 20,000) is kept for
de-duplication, plus the main-screen summary (time and state of the newest received text and its opaque outbox row number; never its
content or key). The key is a hash, not the text, but it is derived from the text: someone who already has a candidate text, sender
and time could confirm it.

**Schema (Task 51).** `gw_inbound.db` is Room version 1; its schema is exported to `android/app/schemas/` and committed. A future
version must add a `Migration` (there is no destructive fallback: an upgrade must never throw away waiting messages) and a test with
`MigrationTestHelper` from the exported JSON; the scaffold is `androidTest/.../GatewayDbMigrationTest`. The DAO's real SQL (insert or
ignore, ordering, the 500-key `IN` lists, ledger pruning, cap eviction across pairings, `secure_delete`) is tested in
`androidTest/.../OutboxDaoTest` on a device or emulator (`./gradlew connectedDebugAndroidTest`; `assembleDebugAndroidTest` compiles
it); the JVM tests keep the in-memory fake DAO.

**Main screen.** "Last message" now also shows received texts: *Received, waiting to upload* / *uploaded to your server* /
*not uploaded (see Messages)*, whichever of the last send and the last received text is newer.

**History resync** (existing messages, inbox and sent box; MMS ride the same request, see the MMS section; needs Read existing messages):
- **Web Resync** (`POST /api/v1/devices/{id}/resync`): the server rings the phone with a `sync` doorbell. The phone flushes the
  outbox and asks `GET /api/v1/device/sync-cursor` for the newest message time the server has. **The first Resync of a pairing
  uploads everything** (all texts in the inbox and sent box), and so does one for a server that has nothing from this phone. Once a
  run over everything has finished (from a Resync or from "All" below; a window, an error or a cancel does not count), a Resync
  uploads everything from **one day before** the server's newest message (duplicates are harmless; the overlap catches texts that
  arrived late). Unpair, re-pair and "removed from the server" forget that, so the next Resync is a full one again. A repeated
  doorbell (same `push_id`) is ignored, and a sync already queued or running is kept.
  (Task 57: before, the first Resync on an empty server took only the last 30 days and any later one only the last day before the
  newest message, so a single live text on the server meant older texts could never arrive through Resync.)
  The server logs every ring as `doorbell: device=<id> type=sync result=ok` (no content); the phone shows the result on Menu,
  Messages and history ("Last upload: N messages"), or "Read existing messages is not allowed" when it lacks the permission. The
  web page does not see that result.
- **Menu, Messages and history, Upload existing messages**: choose 7 days, 30 days (default), 90 days or All, then Start. The page
  shows progress ("N uploaded so far") and a **Cancel** button; the last result stays visible. A new choice replaces a running one.
- History is **never** uploaded automatically: not at pairing, not at app start.
- Read straight from the SMS provider (`content://sms`, types inbox and sent) in pages of 100 ordered by (date, _id), uploaded in the
  same batch format with the same keys as live reception (inbox: the SMS timestamp `date_sent`, sent: `date`), so a text already
  uploaded live is skipped (or is a server duplicate). Messages are not copied into the outbox. Progress is saved after every page,
  so a retry, a reboot or WorkManager's 10-minute limit resumes instead of starting over. Sent messages are uploaded as
  direction `out`; their address must be a number the server can normalise, otherwise that one message is skipped.

**Privacy.** No message content, sender or key is ever logged (log lines carry counts and codes; a test enforces it), written to
preferences or put in crash text. `gw_inbound.db` is app-private and covered by the existing backup exclusions (`allowBackup=false`,
and `backup_rules.xml` / `data_extraction_rules.xml` exclude the `database` domain for cloud backup and device transfer). It is not
additionally encrypted with the Keystore: Android's file-based encryption already protects app data at rest, content is deleted
as soon as the server has it, and a Keystore failure must never lose a text that was received while the phone was locked. Unpair,
re-pair, "removed from the server" (unpair push, `device_unknown`, `device_revoked`) all clear the outbox, the ledger and the
history progress, and cancel `upload-inbound` and `history-sync` work. Rows are tagged with the pairing's device id and are never
uploaded to a different pairing.

**Limits.** 100 messages per call and 5000 characters per body (server limits); senders that are not numbers (alphanumeric ids,
short codes) up to 64 characters; outbox cap 5,000; the subscription id is sent when the broadcast carries one (the SIM slot is not).

**Manual check** (do it yourself; the app never sends an SMS): grant Receive SMS, send a text to this phone's number from another
phone. Within seconds the main screen says "Received, uploaded to your server" and the web app shows it. Airplane mode, receive a
text, turn airplane mode off: it appears once. With Read existing messages granted, Menu, Messages and history, Upload existing
messages (7 days): older texts appear, nothing twice.

**Troubleshooting.**
- Nothing arrives: Setup checklist, Receive SMS must be Done (restricted settings on Android 13+). Battery Unrestricted helps the
  upload run promptly. The Messages page shows "N waiting to upload" and the last upload result (for example `network`,
  `rate_limited`, `http_404`, `unauthorized`).
- "N not uploaded (server refused)": the server rejected those messages (for example an outbound address it cannot normalise);
  their content was deleted on the phone; they are still in your messages app.
- A message uploaded twice in the web app: only if the provider's stored time or sender differs from what the broadcast carried
  (some OEM messaging apps rewrite them); live reception itself is de-duplicated.
- Messages sent by the gateway itself also appear in the phone's sent box, so a history upload sends them as `out` messages too
  (the server stores them next to the API job).

### MMS (picture messages)

Design and the platform evidence: `docs/superpowers/specs/2026-12-25-mms-design.md`. Wire shapes: `docs/api.md`. Shared vectors: `docs/test-vectors-mms.json`.

**Not the default SMS app, so what is possible is limited, and stated here.**

*Receive (a normal feature).* Your messages app (Samsung Messages or Google Messages) downloads each MMS as it always did. SMS Gateway
only **reads it afterwards** from the phone's own MMS storage (`content://mms`, its addresses and parts) with **Read existing messages**
(`READ_SMS`), and uploads it to **your own server**: sender, every group participant, subject, text, the pictures and other parts,
the time and the carrier's Message-ID. It is never downloaded by this app (that would fetch it from the carrier twice and could make
your messages app's own download fail), and nothing in the phone's messages is ever written, changed, marked read or deleted.
- *Wake-up.* A WAP push announcing an MMS (needs the optional **Early MMS notice**, `RECEIVE_MMS`; the same Android permission group as
  Receive SMS, but it must still be requested) starts a series of looks at the storage: after 20 s, 1 min, 3 min, 10 min and 30 min.
  Besides that a change observer reacts while the app process is alive, the app looks once whenever it starts, and the web Resync or
  the settings button "Upload existing messages" run a history scan. Typically an MMS reaches your server 15 to 90 seconds after the
  phone shows it. Without the optional permission the later looks still find it.
- *A message downloaded late (Task 73).* Each look reads the rows from 35 minutes before the newest date seen, and also every row with a
  higher provider `_id` than the last one handled (`in_mms_live_id`, seeded from the first look, never from the start of the storage).
  So an MMS that your messages app finishes downloading hours after its date is still found, as long as the provider gives it a new row id.
  One look reads at most 40 pages per query; a provider that cannot answer the id query keeps the date window only.
  Text parts are read one by one (a very long text can no longer abort the whole look; it is read as a capped stream instead).
- *Not possible without being the default SMS app* (stage 2 of the project): seeing an MMS your messages app has **not downloaded**
  (auto-download off, roaming, mobile data off: only the notification exists, and it is looked for again for a day); delivery and read
  reports; marking read or deleting on the phone; reading **end-to-end encrypted RCS** (RCS chats are not MMS and are **not a supported
  channel**: what Google Messages or Samsung Messages writes to the shared storage may be visible, but newer Android versions
  restrict it, so do not rely on it).
- *Group MMS* are stored and shown with their participants (your own number is left out when the phone can read it). Replying goes
  one to one; group sending is not supported yet.
- *Sizes.* One part up to 8 MiB, one message up to 16 MiB, at most 10 attachments (20 parts with their previews); anything over is left
  out (the text is kept). The phone builds a small preview (JPEG, 320 px, at most 64 KiB) of each image; the full picture is never
  decoded at full size. A text longer than 5,000 characters is cut at 5,000.
- *Wi-Fi only for older messages.* The pictures of messages from a history upload (not the ones that arrive now) are uploaded only on an
  unmetered network when Menu, Messages, **Upload attachments of older messages on Wi-Fi only** is on (the default). The message text
  and details are uploaded at once; the pictures follow when the phone is on Wi-Fi.
- *Upload.* The metadata goes first, then each part the server asks for (so an interrupted upload resumes with only what is missing).
  The picture bytes are read straight from the phone's storage twice (hash, then send); the app keeps no copy. Message text, names
  and picture bytes are never written to the log, only counts and codes.

*Send (Beta, off by default).* Menu, Messages, **MMS sending (Beta)**: until you switch it on, the phone does not advertise the `mms_send`
capability, the server never leases it an MMS job, and an MMS job that still arrives fails with `mms_disabled`. Sending uses the
public `SmsManager.sendMultimediaMessage` with only the **Send SMS** permission (no default-app role and no new permission). The
phone downloads the pictures from your server, checks each one's size and SHA-256 against the signed job, builds the message itself
(a small, tested encoder written for this app, no third-party code), checks it against your SIM carrier's limit and hands it to the
platform's MMS service, which talks to the carrier. The result is `sent` (the carrier accepted it) or `failed`; there is no
`delivered` for MMS.
- *Needs mobile data.* Even on Wi-Fi an MMS goes over the SIM's mobile-data connection (the carrier's MMS access point). With mobile
  data off it fails with `mms_error_data_disabled` or `mms_error_no_data_network` unless your carrier allows MMS without data.
- *The sent copy.* Android's MMS service writes the sent message into the phone's messages for an app that is not the default one;
  whether Samsung Messages or Google Messages shows it in the conversation depends on the phone. Your server always has the record.
  If the copy appears in the phone storage, the upload of "sent" messages recognises it by its Message-ID and does not create a duplicate.
- *Always MMS, never RCS.* A message sent this way goes as a carrier MMS even to a contact you chat with over RCS.
- *Failure reasons* (`reason` of a failed job, never more than a code): `mms_disabled`, `mms_too_large` (over the SIM's carrier limit,
  or 300 KiB when the carrier gives none), `attachment_download_failed`, `interrupted_before_send` (the phone restarted while it was
  still fetching the pictures: nothing was sent, send again), `too_many_attachments`, `invalid_number`, `permission_denied`,
  `invalid_subscription`, `limit_exceeded` (phone-local limits count an MMS as one send), `mms_rejected_<status>` (the carrier's
  answer, raw status number), and `mms_error_<name>` from the platform: `unspecified`, `invalid_apn`, `unable_connect_mms`,
  `http_failure`, `io_error`, `retry`, `configuration_error`, `no_data_network`, `invalid_subscription_id`, `inactive_subscription`,
  `data_disabled`, `mms_disabled_by_carrier`.
- *Crash or restart mid-send is never retried* (same rule as SMS). While the pictures are still being fetched the job has not reached
  the radio: it is reported `failed` with `interrupted_before_send`. From the moment the phone writes its durable "started" mark just
  before calling the platform, a restart means the message may or may not have left: the phone never sends it again and reports
  nothing, and the server turns the lapsed lease into `unknown`. A callback that still arrives later reports the real result. At most
  one MMS is in flight at a time: the next one waits (up to two minutes) for the result of the previous one. A send run hands at most
  one MMS to the platform and then queues a fresh run for the next job (Android stops long expedited runs). If Android stops the run
  while the pictures are still being fetched, the job is marked `failed` / `interrupted_before_send` at once and its files deleted
  (Task 69; before, it stayed half-started until the process died and the server could show `unknown` for a message that never left).
- *Files.* The encoded message is a short-lived file under the app's private `files/mms-out/`, shared with the platform through a
  non-exported FileProvider that exposes only that folder; the read grant given to the phone packages is revoked and the file deleted
  when the result arrives (a start-up sweep removes leftovers older
  than an hour).

*Where it is stored on the phone.* The MMS outbox is a table (`mms_outbox`) in the same private database as the SMS outbox, with the same
secure-delete handling; it holds the message text and references to the phone's parts, never the picture bytes, at most 1,000 rows
(the oldest are dropped, counted and shown by the existing banner). It is erased by Unpair and every other wipe, which also switches the
MMS sending Beta back off.

### What the web Devices page fields mean

- **Status**: `online` = a heartbeat arrived within 2x the phone's interval; `stale` = none for longer than that; `unreachable` = a
  Probe got no heartbeat within 60 seconds; `unregistered` = Google says the push token is gone (the phone repairs it itself on its
  next check-in); `revoked` = unpaired.
- **Last heartbeat**: when the server last heard from the phone. **Battery / Network / App version**: from that heartbeat.
- **Unrestricted battery**: yes only if battery optimisation is off for the app **and** the app is not background-restricted.
- **SIMs**: the list from the last heartbeat; your choice of default SIM is kept while that SIM still exists.

### Manual steps after installing this version

1. Open the app, tap **Setup checklist** and grant what is listed (Send SMS, Phone access, Notifications, then set Battery to Unrestricted).
2. Open Menu, Heartbeat and status, and press **Send heartbeat now**: "Last heartbeat" should say OK within a few seconds.
3. On the web Devices page press **Probe**: within about 15 seconds the status is online and Battery, Network and App version are filled in.

### Troubleshooting: status stale or unreachable

1. Open the app: Menu, Heartbeat and status, "Last heartbeat" (or Server and pairing, **Ping and verify**). "Could not reach the server" means no connection from the phone or a wrong server
   URL; "rejected (401)" means the phone's clock is wrong (set date and time to automatic) or the device was removed on the server, in
   which case unpair and pair again.
2. Setup checklist: Battery must be Unrestricted, or Android may skip check-ins for hours. On some phones also remove the app from
   "Sleeping apps" or "Deep sleeping apps".
3. Press **Send heartbeat now**. If this works but the periodic ones do not, the OS is deferring them: lower the interval or fix the
   battery setting.
4. A phone that was force-stopped does not run anything (including push) until you open the app once.
5. If the pair screen says "This phone's pairing was reset", the encrypted pairing could not be read any more: remove the old device
   in the web UI and pair again. If it says secure storage "cannot be opened right now", wait a minute and reopen the app (nothing
   was deleted).

## Phone sign-in approval

The server side is documented in [api.md, Phone sign-in](api.md#phone-sign-in) (the `auth` / `auth_resolved` doorbells, the
device routes `GET /api/v1/device/auth/pending`, `GET /api/v1/device/auth/{request_id}` and the signed
`POST /api/v1/device/auth/{request_id}/decision`, and the heartbeat capability `phone_auth`); the contract vectors are
[test-vectors-phone-auth.json](test-vectors-phone-auth.json) and the design is
[2026-12-25-phone-auth-design.md](superpowers/specs/2026-12-25-phone-auth-design.md) §5.

When the server administrator turns phone sign-in on, signing in to the web app or the browser extension with your email or mobile number sends a request to the phones of your
account. The browser shows "Sign-in pending" and a 2-digit number; the phone offers three numbers and you tap the matching one.

**Settings** (Menu, **Sign-in approval**):
- **Approve sign-ins on this phone**, on by default. While it is on the phone reports the capability `phone_auth` in every heartbeat (a
  change sends a heartbeat at once), so the server rings this phone. Off: the server stops ringing it at the next heartbeat, and a
  request that still arrives is dropped (`doorbell_auth_disabled`).
- **Require fingerprint to approve sign-ins**, on by default. When on, tapping a number opens the system prompt (fingerprint, face or
  the screen lock) before the answer is sent, and the decision says `uv: true`. Turning it **off** asks for the fingerprint or screen
  lock once (if the phone has one), so someone holding the unlocked phone cannot lower it silently. When off, a tap sends at once with
  `uv: false`; an account with two-factor sign-in is then asked for the authenticator code in the browser. A phone without a screen lock
  can approve only with this setting off ("This phone has no screen lock..."). Both settings belong to the phone and survive an unpair.
- **No screen lock warning** (review M4, accepted risk, Task 74b): while the phone has no secure screen lock (PIN, pattern or password;
  `KeyguardManager.isDeviceSecure` false) the page shows at the top: "This phone has no screen lock. Anyone holding it can approve
  sign-ins and turn off the fingerprint requirement." It is re-checked whenever the page comes back to the foreground. Nothing else
  changes: set a screen lock to close the gap.

**The request** (an `auth` doorbell, encrypted end to end like every doorbell): it carries the request id, the time, the account id,
the correct number, a single-use state, the expiry (2 minutes) and the expected mobile number. The phone checks each field strictly
(request id and state base64url 22-43 characters, the number 10-99, expiry in the future and at most 5 minutes ahead, the account id
equal to the paired account, the mobile E.164 or empty) and drops anything else (`doorbell_bad_auth`). A push id seen before, or a state
the phone already answered, is dropped too, so a replayed or re-sent push never shows a request twice. The account id comes from the
account row of **Server and pairing** (refreshed after the heartbeat); a request that arrives before it is known is dropped and appears
when the app is opened instead.

**The notification** (channel **Sign-in requests**, high importance, so it shows as a heads-up): title "Sign-in request", text "Tap to
review a sign-in to <server host>". The lock screen shows only "Sign-in request" (no number, account, mobile or IP). It has one action,
**Deny**; there is no approve action. It disappears when another phone or the browser ends the request (`auth_resolved`), after this
phone answers, and when it expires. Without the notification permission (Android 13+) nothing is shown: open the app and a **Sign-in
request waiting** card on the main screen opens the same screen (the app asks the server for waiting requests whenever it opens or
returns to the foreground).

**The approval screen** shows the server, the masked account and mobile (when the sign-in used a number), the request time, a
countdown, and, when the optional check with the server succeeds, "Web browser · Chrome on Linux · 203.0.113.7". Then "Which number does
your browser show?" with three large buttons: the correct number and two different random numbers chosen by the phone, in a random
order that stays the same if you rotate the phone or Android restarts the app. Every number button behaves the same (the fingerprint
prompt appears for any of them), so the screen never gives away which one is right. A wrong number is sent as a refusal. **Deny** and
**It wasn't me** send a refusal without the fingerprint prompt. Outcomes: "Approved", "That number did not match", "The sign-in was
refused", "Already answered" (another phone was first), "This request expired", "This request is no longer valid". Without a connection
the screen says "No connection" and keeps trying while it is open, until the request expires; an answer is never sent after expiry.

**What is sent**: `POST /api/v1/device/auth/<id>/decision`, signed with the device key like every other device request, body
`{account_id, chosen_number, decided_ts, decision, mobile, reason?, state, uv}` (compact JSON, sorted keys). A removed phone (401
`device_unknown`/`device_revoked`) is unpaired through the usual path. Unpairing or a removal erases all waiting requests, the
single-use record and the notifications.

**Logs** (tag `GwAuth`): the first 6 characters of the request id and the outcome only; never the number, state, mobile, account, IP
or server host.

**Number already registered (the `notice` doorbell, Task 74b).** A phone number, and a phone, belong to one account on a server
([api.md, Number uniqueness](api.md#number-uniqueness-one-account-per-phone-number)). When someone on the server tries to register
this phone's number (or this phone) on **another** account, the server refuses it, tells the administrator (audit log) and rings this
phone with a `notice` doorbell (`kind: number_conflict`, a time, nothing about the other account; push id `notice-<random>`; vector
[test-vectors-notice.json](test-vectors-notice.json)). The phone then:
- posts a normal-priority notification on its own channel **Account notices** (no heads-up; the channel can be silenced alone): "Someone
  tried to register your phone number on another account on <server host>. If this was you, remove this device from your account
  first." Tapping it opens the app's main (status) screen. Without the notification permission nothing is posted;
- shows the same line as a banner on the main screen until you tap **Dismiss** (a later notice shows it again). Unpairing clears it.
The server sends at most one such notice per other account per day. Anything else in a `notice` (another kind, a push id without the
`notice-` prefix, a missing time) is dropped silently (`doorbell_bad_notice`).

**Battery and Doze**: the request is a high-priority push, which wakes the app even in Doze; the app only checks, stores and notifies
(milliseconds). On Samsung, a phone with the app in "Deep sleeping apps" may not get it: remove the app from that list.

## Task 73 notes

- **Approval screen and screenshots.** The approval screen sets `FLAG_SECURE`: the number and the choices do not appear in screenshots,
  screen recordings or the recents thumbnail (they show black). A debug `screencap` of that screen is black too.
- **Counters.** A sign-in ring that could not be stored (the encrypted sign-in store was unavailable, for example right after a restart
  before the first unlock) counts `doorbell_auth_store_unavailable`; `doorbell_auth_decided` now means only "already answered".
- **Icon.** The launcher icon is an adaptive icon drawn from `docs/brand/logo.svg` (vector drawables, with a monochrome layer for themed icons).
- **TLS.** No certificate pinning (decision, Task 73): servers are self-hosted with certificates of any CA, so a built-in pin would
  break valid setups; trust stays the system store (user CAs are not trusted on this target) plus the signed job manifest.
- **Main thread.** The main screen's heartbeat card state is read on a background thread; the first frame shows an empty card for a moment.

