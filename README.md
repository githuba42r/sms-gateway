# SMS Gateway

Turn an Android phone into an SMS gateway you can drive from anywhere. You post a message to your own server; the server wakes the
phone with a small encrypted Firebase push; the phone sends the text with its own SIM. Texts and pictures the phone receives are
uploaded to your server, where you read, search and forward them. No VPN, no relay: **you host the server and you own the Firebase project.**

- Website: https://sms-gateway.a42r.com/ (overview, privacy policy, terms)
- Releases (Android APK, browser-extension packages, container image): https://github.com/githuba42r/sms-gateway/releases
- Licence: **TBD** (the code is public; no licence has been chosen yet, so none is granted).

## What you get

| Part | What it does |
|---|---|
| **Android app** (APK) | Pairs with your server by QR or code; sends and receives SMS and (Beta) MMS with several SIMs; reports battery, network and delivery status; syncs contacts both ways (optional); approves sign-ins from your phone (optional). Not on Google Play (Play restricts the SMS permissions): you install the APK from the releases page. |
| **Server** (Docker image) | REST API, web app, scheduler and the encrypted store (SQLite, PostgreSQL or MariaDB/MySQL). Holds your Firebase credentials and rings the phone itself. |
| **Web app** | Conversations (threaded, live), send SMS/MMS, Contacts (edit your phone's address book from the browser), devices and SIMs, webhooks, API tokens, sign-in security. |
| **API and API tokens** | Send and read messages from your own software with scoped tokens (`curl`, scripts, home automation). Signed, retried webhooks for received, sent, delivered and failed messages. |
| **Browser extensions** (Chrome, Firefox) | Send a text and browse conversations from the toolbar, with contact names and typeahead. Signs in with OAuth 2.0 + PKCE and a token tied to that one browser. |
| **Sign-in options** | Password (+ optional authenticator code), Google (optional, your own Firebase project), and approval on your registered phone (number matching). |
| **Everything encrypted** | Messages, numbers and contacts are encrypted at rest with the server's master key; the push "doorbell" carries no text and no recipient. |

Roles: an **admin** account manages the server only (users and devices as metadata, push, authentication, email, audit log) and can never
see messages, contacts or attachments. A **user** account registers phones, creates API tokens and webhooks, and sends messages. If you
administer your own server you therefore keep two accounts.

## How it works

```
  your app / script / browser                                  Google FCM
        |  HTTPS (session cookie or API token)                  (encrypted "doorbell" only)
        v                                                            |
  +-----------------------------------------+   wake-up push        v
  |  SMS Gateway server (Flask + waitress)  | ---------------->  +---------+
  |  accounts, jobs, messages, webhooks,    |                    | Android |  sends / receives SMS
  |  scheduler, web UI, SQL database        | <----------------- |  app    |
  +-----------------------------------------+  signed requests   +---------+
        |  HTTPS POST, HMAC-signed                       pull job, report state,
        v                                                upload received SMS, heartbeat
   your webhook receivers
```

## Set it up, step by step

You need: a machine with Docker (a small VPS is fine), a DNS name with HTTPS in front of it, a free Google account for Firebase, and an Android phone (8.0+).

### 1. Run the server (Docker)

```bash
git clone https://github.com/githuba42r/sms-gateway.git && cd sms-gateway/server
cp .env.example .env                      # set PUBLIC_URL=https://sms.example.com (the address people will use)
docker compose -f docker-compose.image.example.yml up -d      # the published image; or ...example.yml up -d --build to build from source
curl http://127.0.0.1:8080/healthz        # {"ok":true,...}
```

Plain Docker works too: `docker run -d --name smsgw --restart unless-stopped -p 127.0.0.1:8080:8080 -e PUBLIC_URL=https://sms.example.com -v smsgw-data:/data ghcr.io/githuba42r/sms-gateway:latest`.
Run exactly **one** container. The image runs as an unprivileged user; the `/data` volume holds the database, `master.key` and `server.pem` (**back it up**: without `master.key` stored messages cannot be read). PostgreSQL: use `docker-compose.postgres.example.yml`.

Put a TLS reverse proxy (nginx or Caddy) in front: complete copy-ready configs, the Server-Sent-Events and upload-size settings, and the checklist are in
[docs/self-hosting.md](docs/self-hosting.md#reverse-proxy-and-tls). The phone only pairs with a public-CA certificate (Let's Encrypt is fine).

Then open `https://your-host/setup` and **create the administrator**. Do it straight away: whoever reaches `/setup` first becomes the administrator
(or run `docker compose exec smsgw python -m smsgw admin create <name>` instead). Then create your normal **user** account under *Users* (invite yourself)
and use that account for everything below.

### 2. Push notifications: your own Firebase project (required to send)

The server works without Firebase but cannot wake a phone to send until this is done. It is free (the FCM tier is enough).
**The web app walks you through it:** sign in as the administrator and open **Settings → Push** (`/admin/fcm`), a three-step wizard with checks, plus an error guide at `/admin/firebase-guide`.
In short:

1. Create a Firebase project (console.firebase.google.com, *Add project*; Analytics is not needed). Add an **Android app** with the package name **`com.a42r.smsgateway`**.
2. Download its `google-services.json` and load it in step 1 of the wizard: the server hands these four public values to each phone when it pairs, so you do **not** rebuild the app.
3. Create a **service-account key** (Firebase console → Project settings → Service accounts → *Generate new private key*, or the Google Cloud console route the wizard shows if that button is disabled) and upload it in step 2. It stays on your server, encrypted.
4. Step 3 checks the whole chain. Never share or commit these files.

### 3. Google sign-in (optional)

Passwords always work. To also offer *Sign in with Google* using the same Firebase project: **Settings → Authentication** (`/admin/auth`) is a six-step guide
(enable the Google provider, add your domain to Firebase's authorised domains, paste the Web app config, choose signup rules). Google sign-in needs a small reverse-proxy rule for the login page,
which that page generates for you and [docs/self-hosting.md](docs/self-hosting.md) explains. Skip it if you only want passwords.

### 4. Email (recommended)

*Settings → Email* (or `SMTP_*` in `.env`) enables invitations, verification and password/authenticator recovery emails. See [docs/self-hosting.md](docs/self-hosting.md#outgoing-email-smtp).

### 5. Install the Android app and pair the phone

1. Download `sms-gateway-<version>-<code>.apk` from the [latest release](https://github.com/githuba42r/sms-gateway/releases/latest) and install it (allow *install unknown apps* for your browser/file manager once).
   Verify the signing certificate SHA-256 shown in the release notes if you like.
2. In the web app (user account) open **Devices → Pair**: a QR code and an 8-character code appear.
3. In the app choose *Scan QR code* (or *Pair with host and code*), check the server name and Firebase project on the confirmation screen, accept the SMS/phone permissions, and pair.
4. Send a test message from **Messages**. Details, permissions (contacts, MMS) and troubleshooting: [docs/android.md](docs/android.md).

### 6. API tokens and webhooks (for your own software)

In the web app, **API tokens → API tokens → create** (scopes `send` and/or `read`, optionally tied to one phone). The token is shown once.

```bash
curl -X POST https://sms.example.com/api/v1/messages \
  -H "Authorization: Bearer smsgw_XXXXXXXX" -H "Content-Type: application/json" \
  -d '{"to":"+61412345678","text":"hello from curl"}'
```

Webhooks (signed with HMAC, retried, with a delivery log) are under **Webhooks**. Everything is documented in [docs/api.md](docs/api.md).

### 7. Browser extensions

Chrome and Firefox store listings are coming; until then use the packages from the release page (or build them: `cd extension && ./build.sh chrome|firefox`).
Chrome: `chrome://extensions` → Developer mode → *Load unpacked*. Firefox: `about:debugging` → *This Firefox* → *Load Temporary Add-on*.
Open the extension, **enter your server address** (https only), and sign in: your browser opens your server's own sign-in page (password, Google or phone approval) and a consent screen, then the
extension receives a token that works only from that browser and can only send/read messages and read contact names. Revoke it any time under **API tokens → Extension tokens**. See [extension/README.md](extension/README.md).

### 8. The project website (optional)

`website/` is a static site (overview, privacy, terms); any static host will do. Deployment of the official one is in [docs/releasing.md](docs/releasing.md).

## Operating it

Backups, upgrades, key rotation, limits and the security checklist are in [docs/self-hosting.md](docs/self-hosting.md). Removing a phone and what is wiped: [docs/device-removal.md](docs/device-removal.md).
Contacts sync and two-way editing: [docs/contacts.md](docs/contacts.md). Roadmap of later stages: [docs/roadmap.md](docs/roadmap.md).

## Repository layout

| Path | What |
|---|---|
| `server/` | Python 3.11 server (`smsgw` package), web app, Dockerfile, compose examples |
| `android/` | Android app (Kotlin, Jetpack Compose) |
| `extension/` | Chrome + Firefox extension (Manifest V3) |
| `website/` | Static project website |
| `docs/` | Self-hosting, API reference, Android, contacts, releasing, design specs (`docs/superpowers/`) |
| `deploy/oracle/` | Reference deployment of the official instance (systemd + nginx) |
| `scripts/` | Release-key and CI-secret helpers |

## Building and testing from source

```bash
# server
cd server && python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                    # SQLite; set TEST_DATABASE_URL for PostgreSQL / MariaDB
node --test tests/web/js            # web-app unit tests
# extension
cd extension && node --test tests && ./build.sh chrome && ./build.sh firefox
# android (JDK 17, Android SDK 36)
cd android && ./gradlew testDebugUnitTest lintDebug assembleDebug
```

Releases are cut by tagging; GitHub Actions builds the signed APK, the image, the extension packages and the release, and deploys the official server: see [docs/releasing.md](docs/releasing.md).
