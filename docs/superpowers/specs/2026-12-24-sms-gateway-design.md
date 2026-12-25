# SMS Gateway — Design

Status: draft for review. Date: 2026-12-24.

## 0. Amendment (user, 2026-12-24, after approval) — federation removed; supersedes anything below that conflicts

- **No federation.** There are no master/slave roles, relay endpoint, routing tuples, `X-Federation-*` signing, enrolment handshake or relay gate. Anywhere below that mentions them (goal 5's relay, §5, §5.1, the relay parts of §6.1, §8's federation line, §14a "Relay scoping", "Relay gate" and "Standalone", phase-3 relay wording) is void.
- **Every server is independent and talks to FCM itself** with the Firebase project its operator configures (server holds that project's service-account key; the app gets that project's public client options at pairing, per §14a "Self-hosted FCM project"). The user's own cloud server is just this same server product, run with `IDENTITY_PROVIDER=firebase` (Google sign-in) and its own Firebase project. Self-hosters normally use `IDENTITY_PROVIDER=local`; both providers are available on every server.
- **Paid service retained, operator-run.** Billing is part of every server so *any operator* can charge their own users: plans, a prepaid credit ledger, metering per message (and storage), a `BILLING_ENFORCEMENT` flag (default off; when on, an account with no credit gets HTTP 402 on send), and a `PaymentProvider` interface with PayPal as the first implementation using the operator's own credentials. Built in the billing plan (phase 3), not phase 1. What is charged for is the operator's choice, not a relay.
- **App Firebase options:** the APK ships with the user's cloud project's options as the default; a pairing response with an `fcm` block overrides them (spike-verified, see §14a).

## 1. Intent

Turn an Android phone into an SMS gateway that can be driven from the cloud, with no VPN (Tailscale) between the caller and the phone. A caller posts "send this text to this number" to a cloud server; the server wakes the phone with a Firebase Cloud Messaging (FCM) push; the phone calls home, fetches the job, and sends the SMS. Texts received on the phone are pushed to the server, so they can be read, searched and replied to from a web app and from Chrome and Firefox extensions, and forwarded to other systems by webhook.

Motivating case: AndroidOpenDoor's admin app texts an install/configure link to new users, today through the third-party "SMS Gateway for Android" app over Tailscale, and it fails off-network. The same pattern (app → cloud → phone) removes that dependency. (OpenDoor is **not** changed by this project; see non-goals.)

This is a **fully independent product** from MDRender. It deliberately copies MDRender's cloud-push design (master/federated servers, FCM doorbell, QR pairing, billing) but shares no code, no Firebase project, no deployment and no settings with it.

## 2. Goals

1. Send SMS from a registered phone by an authenticated API call to a server, from anywhere on the internet.
2. Receive SMS on the phone and store it on the registered server in near real time.
3. Web app: view conversations, search, send, manage devices, SIMs, webhooks and (admin) users.
4. Chrome and Firefox extensions (Manifest V3): view, send and receive notifications, bound to an account.
5. Federation: anyone can self-host a server ("federated server") with local username/password accounts and register their own phones. A federated server relays FCM wake-ups through the master server, which holds the only Firebase credentials. Relay is a paid feature.
6. Master cloud server: Firebase (Google) sign-in, free and paid plans like MDRender.
7. Multiple devices per account, a default sending device, multiple SIMs per device with a per-device default number, per-message SIM choice.
8. Availability tracking: the app heartbeats; the server can also probe a device via FCM.
9. Webhooks per device / SIM number on message received, sent, delivered, failed (e.g. forward to Slack).
10. Pluggable persistence layer.

## 3. Non-goals (first release)

- **No changes to AndroidOpenDoor.** The project delivers the gateway service only; OpenDoor integration is a later, separate piece of work.
- **No MMS** (send or receive). Planned as a later phase; see §12. **Superseded (2026-12-25):** MMS receive and send (Beta)
  are in the MVP; see `2026-12-25-mms-design.md`.
- **No Firestore backend.** The database layer must be designed so it can be added later.
- **No blind (zero-knowledge) mode.** The server can read message content.
- No Google Play distribution (Play restricts the SMS permission group to default SMS handlers). Distribution is APK via GitHub (F-Droid later, optional).
- No default-SMS-app replacement: the app is a gateway, not a messaging client.
- iOS is out of scope.

## 4. Anti-goals

- A design that needs the phone and caller on the same network, or any inbound port open on the phone.
- Message content or recipients visible to Google (FCM carries only an opaque, encrypted, constant-size wake-up).
- A federated server needing Firebase credentials of its own, or any ability to read other servers' data.
- Silent loss: a job that cannot be delivered must end in a visible failed/expired state, not vanish.

## 5. Architecture overview

```
 caller (API client, web app, extension)
        │  TLS, account auth
        ▼
  registered server  ──(federated only: signed relay request)──►  master server
  (master or federated)                                               │ FCM v1
        ▲                                                             ▼
        │  TLS, device auth                                    Google FCM
        └──────────────────────  phone (gateway app)  ◄─────── encrypted doorbell
```

- Every account and every device belongs to exactly one **registered server**. All content (jobs, messages, attachments later) flows between phone and registered server only. The master never sees content from a federated server's accounts; it only relays a doorbell.
- FCM is **only a doorbell**: a constant-size data message `{p, i}` (ciphertext + IV), high priority, containing no recipient or text. On receipt the phone calls its registered server to fetch the work.
- Because the master/federated split mirrors MDRender, the builder should read MDRender's `docs/superpowers/specs/2026-07-25-cloud-push-design.md` and `2026-09-29-federated-push-server-design.md` and its `server/app/{fcm,trigger,crypto,federation*,pairing,billing}.py` as the reference design. Reference only: re-implement, do not import.

### 5.1 Roles

`ROLE` = `master` | `slave` (federated) | `standalone`, auto-detected like MDRender (FCM service account present → master). Master: Firebase sign-in, billing, relay endpoint, FCM credentials. Federated: local accounts, signs relay requests with its RSA keypair (Bearer + `X-Federation-*` timestamp/nonce/signature headers), enrolled by operator-consented handshake with the master admin. Standalone: master features without federation, for a single self-run installation that has its own Firebase project.

## 6. Core flows

### 6.1 Outbound send
1. Client `POST /api/v1/messages` (recipient(s), text, optional `device_id`, optional `sim`). Server resolves device (explicit → account default) and SIM (explicit → that device's default number), normalises recipient to E.164, stores a job `queued`.
2. Server sends the doorbell: master sends FCM directly; a federated server calls the master's relay endpoint with the device's FCM token (registered to the master as a no-PII routing tuple, as in MDRender).
3. Phone decrypts the doorbell, calls `POST /api/v1/device/jobs/pull` with device auth, receives the job as a signed manifest, sends the SMS via `SmsManager` on the chosen subscription, and reports `sent` / `delivered` / `failed` per segment via `PendingIntent` results.
4. Server updates job state, fires webhooks, and the web app / extensions update live.
5. Retry like MDRender: doorbell re-sent on a schedule until the device acks (default 5 attempts, 30 min apart); job expires after a configurable TTL (default 24 h) and becomes `failed(expired)`.

Idempotency: clients may pass an `Idempotency-Key`; the doorbell IV is derived so retries are byte-identical.

### 6.2 Inbound
Phone's `SMS_RECEIVED` receiver (and a content-observer / periodic sweep as a safety net) uploads each message to its registered server (`POST /api/v1/device/messages`), tagged with device, SIM subscription/number, sender, timestamp, and a device-side message id for de-duplication. Upload goes through a WorkManager queue so it survives being offline and retries with backoff. No FCM is involved.

### 6.3 History sync on demand
Because phones upload as messages arrive, the server's history is normally complete. A client may also request a **resync**: the server sends a doorbell of type `sync` carrying a cursor; the phone uploads any messages (SMS inbox/sent) newer than the server's cursor that it hasn't uploaded, de-duplicating by device message id. First pairing offers an optional "import existing messages" (all / last N days / none).

### 6.4 Availability
- App heartbeats `POST /api/v1/device/heartbeat` every N seconds (app setting, default 3600), including battery, network type, SIM list, app version, whether battery optimisation is unrestricted.
- Server can probe: a `ping` doorbell; the phone replies with a heartbeat. Device status: `online` (heartbeat within 2× interval), `stale`, `unreachable` (probe unanswered), `unregistered` (FCM reports the token as invalid or the device was unpaired).
- A device that stays unreachable has its queued jobs failed once their TTL passes; the owner can optionally be notified (email, webhook).

## 7. Accounts, devices, clients

- **Account** on a registered server. Master: Firebase sign-in (Google, as in MDRender's `firebase_signin.py`); federated: local username/password (PBKDF2 or better, with lockout). Federated signup is optional and admin-approved: signup creates a pending account that an admin must approve (this is new relative to MDRender, which approves devices/slaves but not accounts). Email verification and IP/ASN/email-domain bans as in MDRender are optional (carry over if cheap).
- **Device** registration: account page shows a QR (and a human-typable one-time code) with `{v, server_url, server_pubkey, token, expires}`; single-use, 15-minute TTL. The app scans or accepts the code and registers with its FCM token and a Keystore-bound public key, signs the registration, and receives a `device_auth` secret. Device↔server authentication is the secret plus request signatures with the device key (builder to choose the exact scheme, mirroring MDRender's `/api/register-device`).
- A logged-in account can use **every device** on that account. An account has a **default sending device**; each device has a **default SIM/number** (server-side setting) and can expose several numbers; a send may override both.
- **Extensions** are linked to an account with a one-time code or link (device-code enrolment, like `mdrender-send --enrol`), receive a token limited to API scopes (read/send), and appear in the account's "connected clients" list where they can be revoked.
- **API clients/tokens**: personal API tokens (scoped) for services such as OpenDoor's admin app later. A simple HTTP API is the integration surface.
- Roles: admin (federated: approves accounts, manages settings; master: plans/billing/federation) and user.

## 8. Security and encryption

- TLS on every call (client→server, phone→server, slave→master, server→webhook receivers where the URL is https; plain http webhooks allowed only if explicitly enabled).
- **Doorbell:** AES-256-GCM under a per-device `push_key` shared at registration; IV = HMAC(push_key, push_id)[:12]; plaintext `{v, type: send|sync|ping, server_url, push_id, challenge_key}`; constant size. Job and sync manifests fetched over TLS are RSA-signed by the server key whose public part is delivered in the pairing QR (3072-bit, RSA-SHA256 PKCS1v15 as MDRender, or a modern equivalent chosen by the builder). The app drops anything not matching.
- **At rest:** message bodies, recipient/sender numbers (the sensitive columns), webhook secrets and any attachments are encrypted with server-held keys (envelope: data key per record or per account, wrapped by a master key from the environment / file; key rotation supported). No blind mode.
- Federation requests signed and replay-protected (timestamp + nonce) as MDRender.
- Webhook payloads are HMAC-SHA256 signed with a per-webhook secret.
- Logs mask phone numbers (last 3 digits only), as OpenDoor does today.
- Rate limits per account and per device; per-account send caps (anti-abuse, and the carrier will block runaway senders).

## 9. Webhooks

Per account, scoped to a device and optionally one SIM number: events `message.received`, `message.sent`, `message.delivered`, `message.failed`, `device.offline` (optional). Delivery: JSON POST (`id`, `event`, `device`, `sim`, `from`/`to`, `text`, `timestamp`, attachment links when MMS exists), `X-Signature` HMAC header, retries with exponential backoff (e.g. 6 attempts over ~1 h), a recent-delivery log with status/response in the web app, and a body template option so a Slack incoming-webhook URL works (`{"text": "{{from}}: {{text}}"}`). Webhook URLs to private/loopback addresses are blocked on the master (SSRF guard); federated operators can allow them.

## 10. Persistence

All storage goes through a **repository layer** (interfaces per aggregate: accounts, devices, SIMs, jobs, messages, webhooks, deliveries, settings, federation, ledger, tokens), not SQL scattered through handlers.

- First release backends: **SQLite** (default, zero-config), **PostgreSQL**, **MySQL/MariaDB**. Selected by `DATABASE_URL`-style config; migrations are managed by one tool and run on all three; the same test suite runs against every backend in CI.
- Design the interfaces so a **Firestore** backend can be added later: no cross-aggregate joins or multi-row transactions in the interface where avoidable; queries expressed as named operations (e.g. "messages for account X after cursor"), not free-form SQL. Firestore itself is not built now.
- Scalability note: MDRender is SQLite + single process. This server should keep handler state out of process memory (queues, locks, rate limits behind interfaces) so the Postgres/MySQL option can run more than one replica.

## 11. Components and tech choices

These are **the author's defaults, not agreed with the user** unless marked; the builder may change them with a stated reason:

- Monorepo in this repository: `server/`, `android/`, `web/`, `extension/`, `docs/`, packaging/deploy.
- **Server:** Python 3.11+, Flask on waitress, modular (not a single giant file), Docker image, compose examples for master and federated; pytest. (User agreed to "copy the MDRender design"; the language stack is the author's call.)
- **Android app** (`com.a42r.smsgateway`, suggested): Kotlin, Compose, Hilt, Room, WorkManager, minSdk 26, targetSdk current; foreground service for sends; QR pairing via Play Services code scanner or ML Kit; Android Keystore keys; settings: heartbeat interval, import-history, SIM defaults, battery-optimisation onboarding ("Unrestricted" is required for reliable background sends, per OpenDoor's experience).
- **Web app:** served by the server, no heavy framework required (server-rendered + vanilla JS or a light framework — builder's choice); live updates by SSE or WebSocket/polling.
- **Extensions:** Manifest V3, shared JS with the web app, Chrome and Firefox builds from one codebase; popup + notifications + conversation view; options page with server URL and enrolment code.
- **CLI** (optional, later): `smsgateway-send`, modelled on `mdrender-send`.
- Versioning: semver in `version.properties`, release-candidate tags on non-main branches, conventional commits, as the user's other Android projects.

## 12. Phases

1. **Server + Android app, SMS only**, master and federated roles, SQLite/Postgres/MySQL, QR pairing, heartbeat/probe, send and receive, REST API, webhooks, basic web app. *Releasable on its own.*
2. **Web app polish** (conversations, search, SIM selection, device management, admin screens) and **browser extensions**.
3. **Billing and plans** on the master (prepaid ledger/plans like MDRender, relay as a paid feature, `BILLING_ENFORCEMENT` off by default) — the relay feature gate must exist in phase 1 as a flag even if billing is not built.
4. **MMS** (moved into the MVP on 2026-12-25: `2026-12-25-mms-design.md`; stage 2 = default SMS app) (send/receive attachments, fetched by the phone from the registered server; requires investigation of Android constraints: receiving MMS content generally needs default-SMS-app role or carrier-APN workarounds).
5. Later: Firestore backend, OpenDoor integration, CLI, F-Droid.

## 13. Constraints and risks

- Android: background sends need a foreground service and battery-optimisation exemption; Android 12+ restricts starting foreground services from the background, but FCM high-priority messages are exempt for short work — verify on target devices (the user's Samsung S25).
- Carrier limits: SMS rate caps, multipart handling; the server must cap and queue sends.
- SMS permissions mean the APK cannot ship on Google Play.
- Only the master can hold Firebase credentials; if the master is down, federated sends and probes cannot wake devices (heartbeat-only status remains). Surface this clearly rather than dropping silently.
- Firebase service-account keys must never be committed (MDRender keeps one on disk, gitignored; same rule here).
- Any data in SMS (OTP codes, links) is sensitive: at-rest encryption, masked logs, retention limits and an account/device deletion that really deletes.

## 14. Left to the builder

Exact auth scheme between device and server, signature algorithms, migration tool, web framework, real-time transport, package/ID naming, retention defaults, rate-limit numbers, and the exact UI. Choices must be written in the implementation plan with reasons.

## 14a. Resolved details (added after builder review)

**Answered by the project / earlier conversation**
- **Reference material:** `/home/philg/src/AndroidStudioProjects/MDRender` (local checkout; specs in `docs/superpowers/specs/`, server in `server/app/`, Android push code in `app/src/main/java/com/a42r/mdrender/cloudpush/`). It is the authoritative model for the federation handshake, relay endpoint, signed `X-Federation-*` headers, routing tuple and register-device scheme. Diverge only with a reason written in the plan. Never read or copy `server/fcm-service-account.json`.
- **Doorbell keys:** the registered server holds each device's `push_key` and builds/encrypts the doorbell itself (as MDRender slaves do). The master receives only ciphertext plus the device's FCM token and forwards it; it cannot read the doorbell. Constant size is enforced by each sender and rejected by the relay if wrong.
- **Search/encryption:** see "Author's calls" below.

**Author's calls (the user can overrule)**
- **Relay scoping:** a federated server publishes a routing tuple (account, device, FCM token) to the master; the master accepts relay requests only for tuples published by that same enrolled server, so one server cannot wake another's devices. Token rotation/removal is a PUT/DELETE on the same resource. Unknown device → 404, not a silent drop.
- **Job states:** `queued → leased → sent → delivered | failed`, plus `expired` and `unknown` (lease ran out without a report; never auto-resent, see "Decided by the user"). `jobs/pull` takes a lease (default 120 s). Multipart: the message is `sent` when all segments are sent, `delivered` when all are delivered, `failed` if any segment fails.
- **Standalone (fully self-hosted, no federation) is in scope for phase 1.** It is a master-role server configured with the operator's own Firebase project and no federation, so it needs no main-server relay and no paid plan. See "Self-hosted FCM project" below.

**Decided by the user**
- **Crash mid-send: never retry.** If a leased job's phone stops reporting, after the lease expires the job becomes `unknown` ("may or may not have been sent; check the phone / resend manually"), never auto-resent. This replaces the earlier lease/retry assumption: doorbell retries apply only until the phone pulls the job; once pulled, the send is at-most-once.
- **Repository is private for now.** Licence is deferred; do not publish examples containing real keys. Revisit before any public release.

**Self-hosted FCM project (user request, 2026-12-24)**
- The app is built **without a bundled `google-services.json` default** for self-hosted use, and initialises Firebase at runtime from options the server provides at pairing: `projectId`, `applicationId`, `apiKey`, `gcmSenderId`. These are public client identifiers. The server's service-account private key is **never** sent to the app; it stays on the server (encrypted at rest) and is used only to send FCM.
- The pairing QR / registration response carries an optional `fcm` block. If present, the app uses a named `FirebaseApp` for that project and gets its token from it; if absent, it uses the main project's built-in options (master/federated relay mode). Re-pairing wipes the old token (`deleteToken`) and registers a new one.
- The operator registers an Android app with the gateway's package name in their own Firebase project, supplies the service-account JSON to the server, and the server exposes the client options to pair devices. The server validates the service-account file at setup (token mint test) and shows setup instructions in its admin page.
- **Verification spike is the first task in the plan.** It must prove on the S25 that an app can (a) initialise a secondary FirebaseApp at runtime from server-supplied options, (b) obtain an FCM token, (c) receive a data message sent from that project's service account in the background and in Doze, and (d) switch to a different project cleanly. If it fails, the fallback is that self-hosters build the APK with their own `google-services.json`.
- **One pairing per app install.** Re-pairing to another server wipes the old pairing and its local queue.
- **Search:** decrypt in the application. Phone numbers also get an HMAC blind index (keyed, per account) for conversation lookups and exact-number search; body search scans a recent window (default 90 days), with the limit documented. Assumed volume: a few hundred messages per account per month, hard ceiling in the low tens of thousands per account in phase 1.
- **Replicas:** phase 1 is designed for, tested on, a single replica. Queues, locks and rate limits sit behind interfaces with in-process implementations.
- **Relay gate:** a per-federated-server flag on the master (`relay_enabled`). When off, relay requests get HTTP 403 `relay_not_enabled`, and the federated server shows that in its admin UI and fails the wake-up visibly.
- **API tokens:** belong to one account, with optional restriction to one device and scopes (`send`, `read`).
- **CI:** GitHub Actions with Postgres and MySQL service containers.

## 15. Success

A phone paired to a self-hosted federated server can, from outside any shared network: send a text through an API call, receive texts into the web app within seconds, be probed for availability, forward a received text to a Slack webhook, and switch the same server between SQLite and Postgres without code changes — with the master relaying only doorbells.
