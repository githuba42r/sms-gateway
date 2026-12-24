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
