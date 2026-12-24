# Android app: manual steps and behaviour (Task 37)

This page supersedes the pairing and receive-and-send checklists in `docs/acceptance-phase1.md` wherever they differ
(confirm-before-pair, pairing by host + code, token rotation, phone-local limits). Kept in its own file so the web-UI
checklist can be edited independently.

## Pair by QR (with the confirmation screen)

1. Web UI, Devices, Pair: a QR code appears.
2. App, "Scan QR code". Accept the phone-permission prompt (SIM numbers; declining registers the phone with no numbers).
3. Scan. **Nothing has changed on the phone yet.** A dialog shows the server **host** exactly as the phone will use it
   (international names appear as punycode, `xn--...`), the Firebase **project id**, and "This server will be able to send SMS
   from this phone".
4. Check the host is your server. **Cancel** leaves the phone exactly as it was (an existing pairing is not touched).
   **Pair** wipes any old pairing, creates the device key, gets an FCM token and registers.
5. A server address that is not `https://host[:port]` (user name, query, fragment, `..`, sub-path, http, malformed) is
   refused with "The server address ..." before any key or token is created. Redirects are never followed.

## Pair by host and code (no QR)

1. App, "Pair with host and code". Enter **Server host** (for example `sms.example.com`, optionally `:port`; no `https://`,
   no path) and the **8-character code** from the web UI.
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
pairing. On every app start, on every send-worker run and on `onNewToken` (kept as a bonus) the app compares the live token with the
stored one and, if different, calls the signed `PUT /api/v1/device/fcm-token`. The stored value changes only after a 2xx, so a
failure is simply repeated: network or 5xx/429 retries through WorkManager unique work `fcm-token-sync` with exponential backoff;
401 raises the "server rejected this phone" notice (check the phone's clock first). To test: Settings, Apps, SMS Gateway,
Storage, clear nothing; instead in the web UI watch the device's `device.fcm_token.update` audit entry after you reinstall
Google Play services data or wait for Google to rotate the token.

## Backup, transfer and a lost key

The app is excluded from cloud backup and from device-to-device transfer (`dataExtractionRules`, `fullBackupContent`,
`allowBackup=false`). If the Keystore key that protects the encrypted pairing is lost anyway (restore, lock-screen reset), the
app resets its secure storage and starts **unpaired** with an explanation instead of crashing; pair again.

## If registration succeeded but the phone could not save it

The app retries the save once. If it still fails, the error names the device id: delete that device in the web UI (Devices) and pair again.

## Maintenance note: androidx.security-crypto is end-of-life

`androidx.security:security-crypto` (EncryptedSharedPreferences, MasterKey) is deprecated and receives no more releases. The
secure stores are already behind the small `KeyValueStore` interface (`RecoveringKv`, `EncryptedPrefsKv`). Plan: before the app is
distributed beyond the owner, replace `EncryptedPrefsKv` with a store of the same interface backed by an AES-256-GCM key kept in
AndroidKeyStore (non-extractable, encrypting a JSON blob in a private file or DataStore), migrating by reading the old file once
and deleting it; Tink's `AndroidKeysetManager` is the alternative. Nothing else in the app needs to change.

## Release build

`./gradlew assembleRelease` runs `checkReleaseHasNoDebugCode`, which fails the build if the release APK mentions the debug-only
probes (`DebugDoorbellReceiver`, `DebugFcmProbe*`, `GwProbe`). R8 minification is enabled for release with keep rules in
`android/app/proguard-rules.pro`.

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

### Phone-local limits (Settings section of the app, paired screen)

Counted on the phone in its encrypted store; **the server cannot read or change them**. Defaults: 60 sends per hour and 300 per day
(sliding windows, configurable 1 to 1000 and 1 to 5000), at most **12 SMS parts** per message (fixed; emoji and non-Latin text need
more parts: an emoji message holds about 67 characters per part), premium-rate and shared-cost prefixes blocked (+1 900, +44 9, +61 19, +61 1900 and
others; the list is the resource `res/raw/premium_prefixes.txt`) and an optional "Only numbers in my SIM's country" switch (off by
default; if the SIM's country is unknown while it is on, sends are refused). A refused job is reported `failed:limit_exceeded`; the app
shows the reason ("hourly limit reached", "premium-rate or shared-cost number", ...) and when. A refused attempt does not use quota.
To lift a limit deliberately, change it in Settings and tap Save limits.

### SMS permission, permanent denial and "restricted settings"

If you denied SMS permission and Android no longer shows the dialog, the app shows **Open App info** (opens this app's system page).
On Android 13 and newer, an app installed from a file (not the Play Store) cannot be granted SMS permission until you open App info,
tap the three-dot menu (top right) and choose **Allow restricted settings** (Android 15 asks for your screen lock); then return and tap
Allow sending SMS. The app shows this text whenever SMS permission is missing on Android 13 and newer.

### Unpair

Unpairing also cancels queued work and clears the job ledger, including reports still waiting, so nothing is ever sent to a newly
paired server on behalf of the old one. (Limit counters are kept.)

### Manual checks for Task 37B

1. Phone clock deliberately 3 minutes fast (turn off automatic time): a queued message is still sent and not reported `lease_too_short`.
2. Lower "Max sends per hour" to 1, send two messages: the second fails `limit_exceeded`, and the app says "hourly limit reached".
3. Queue a message to a number starting `+1900...` (use a number you control only if you turn the premium block off; with it on it must fail `limit_exceeded` without any SMS leaving the phone).
4. Force-stop the app in the middle of a send (large multi-part message): afterwards the job ends `unknown` on the server within about 2 minutes, and the phone does not resend it.
5. Send to a number that is switched off or invalid at the carrier: the job ends `delivered` only with a real delivery report; a permanent-failure report shows `failed` with `delivery_failed`.
