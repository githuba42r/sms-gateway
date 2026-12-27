# SMS Gateway

Turn an Android phone into an SMS gateway you can drive from anywhere. You post a message to your own server; the server wakes the
phone with a small encrypted Firebase push; the phone sends the text with its own SIM. Texts and pictures the phone receives are
uploaded to your server, where you read, search and forward them. No VPN, no relay: **you host the server and you own the Firebase project.**

- Website: https://sms-gateway.a42r.com/ (overview, privacy policy, terms)
- Releases (Android APK, browser-extension packages, container image): https://github.com/githuba42r/sms-gateway/releases
- Licence: **not decided yet.** The repository is public by design, but until a licence is chosen none is granted.

## What you get

| Part | What it does |
|---|---|
| **Android app** (APK) | Pairs with your server by QR or code; sends and receives SMS and (Beta) MMS with several SIMs; reports battery, network and delivery status; syncs contacts both ways (optional); approves sign-ins from your phone (optional). Not on Google Play (Play restricts the SMS permissions): you install the APK from the releases page. |
| **Server** (Docker image) | REST API, web app, scheduler and the encrypted store (SQLite, PostgreSQL or MariaDB/MySQL). Holds your Firebase credentials and rings the phone itself. |
| **Web app** | Conversations (threaded, live), send SMS/MMS, Contacts (edit your phone's address book from the browser), devices and SIMs, webhooks, API tokens, sign-in security. |
| **API and API tokens** | Send and read messages from your own software with scoped tokens (`curl`, scripts, home automation). Signed, retried webhooks for received, sent, delivered and failed messages. |
| **Browser extensions** (Chrome, Firefox) | Send a text and browse conversations from the toolbar, with contact names and typeahead. Signs in with OAuth 2.0 + PKCE and a token tied to that one browser. |
| **Sign-in options** | Password (+ optional authenticator code), Google (optional, your own Firebase project; link up to 5 Google accounts per account, and optionally require Google sign-in for users while administrators keep their password at `/admin/login`), and approval on your registered phone (number matching). Forgotten passwords are reset by an emailed one-time link (needs SMTP and a verified email; administrators too). |
| **Everything encrypted** | Messages, numbers and contacts are encrypted at rest with the server's master key; the push "doorbell" carries no text and no recipient. |

Roles: an **admin** account manages the server only (users and devices as metadata, push, authentication, email, audit log) and can never
see messages, contacts or attachments. On a user's page (**Users**, then the account) the admin can edit any other account: display
name, username and email address (a new address is confirmed by its emailed link), set a new password, turn two-factor off and unlink
Google accounts; every change is audit-logged by field name. A **user** account registers phones, creates API tokens and webhooks, and
sends messages. If you administer your own server you therefore keep two accounts. In the web app the admin sees only **Users** and
**Settings**; a user sees **Messages, Conversations, Contacts, Devices, Webhooks, API tokens**. Both open *Your account* (display name and
username, password, email address, two-factor on or off, linked Google accounts) with their name in the header, and the full page through
the shield icon next to it (*Account security*, `/account/security`).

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

**Before you start, you need:**

- A Linux machine with Docker and the compose plugin (a small VPS is fine), reachable from the internet on ports **80 and 443**
  (open them in the firewall / cloud security group; port 8080 stays private).
- A DNS name for it (an `A`/`AAAA` record such as `sms.example.com` pointing at the machine) and an HTTPS certificate from a public CA.
  Caddy gets a Let's Encrypt certificate by itself; with nginx use certbot. The phone refuses self-signed and private-CA certificates.
- A Google account, for your own (free) Firebase project.
- An Android phone with **Android 8.0 or newer, Google Play services** (push and the QR scanner need it) and a SIM that can send SMS.

Steps 1-5 are done as the **administrator**, steps 6-8 as your **user** account.

### 1. Run the server (Docker)

```bash
git clone https://github.com/githuba42r/sms-gateway.git && cd sms-gateway/server
cp .env.example .env                      # then edit .env: PUBLIC_URL=https://sms.example.com and TRUST_PROXY=true
docker compose -f docker-compose.image.example.yml up -d
curl http://127.0.0.1:8080/healthz        # {"ok":true,...}
```

- `PUBLIC_URL` is the address people and phones will use (https, no path). It goes into every QR code and emailed link.
- `TRUST_PROXY=true` is right when, as below, a reverse proxy on the same machine is the only way in. Every other setting has a working default (`.env.example` explains each).
- `docker-compose.image.example.yml` runs the published image (`ghcr.io/githuba42r/sms-gateway`, pin a version with `SMSGW_TAG=x.y.z` in `.env`).
  To build from source instead (also the way to go if the releases page has no release yet): `docker compose -f docker-compose.example.yml up -d --build`.
- PostgreSQL instead of SQLite: `docker-compose.postgres.example.yml` (uncomment and set `POSTGRES_PASSWORD` in `.env`; letters, digits and `-_.~` only).

Plain Docker works too:

```bash
docker run -d --name smsgw --restart unless-stopped -p 127.0.0.1:8080:8080 \
  -e PUBLIC_URL=https://sms.example.com -e TRUST_PROXY=true -v smsgw-data:/data ghcr.io/githuba42r/sms-gateway:latest
```

Run exactly **one** container. The image runs as an unprivileged user; the `/data` volume holds the database, `master.key` and `server.pem` (**back it up**: without `master.key` stored messages cannot be read).

Put a TLS reverse proxy (nginx or Caddy) in front: complete copy-ready configs, the Server-Sent-Events and upload-size settings, and the checklist are in
[docs/self-hosting.md](docs/self-hosting.md#reverse-proxy-and-tls). Check it from outside: `curl https://sms.example.com/healthz`.

Then open `https://sms.example.com/setup` and **create the administrator**. Do it straight away: whoever reaches `/setup` first becomes the administrator
(until then every page redirects to `/setup`). Instead of the page you can create it from the host; it asks for the password twice:

```bash
docker compose -f docker-compose.image.example.yml exec smsgw python -m smsgw admin create <name>   # compose (use the -f file you started with)
docker exec -it smsgw python -m smsgw admin create <name>                                           # plain docker
```

Afterwards `/setup` answers 404. The same CLI resets a lost password (`admin reset-password <name>`); see [docs/self-hosting.md](docs/self-hosting.md#quick-start).

### 2. Push notifications: your own Firebase project (required to send)

The server works without Firebase but cannot wake a phone, so it cannot send and a phone cannot pair, until this is done. It is free (the FCM tier is enough).
**The web app walks you through it:** sign in as the administrator and open **Settings → Push messaging (FCM)** (`/admin/fcm`), a three-step wizard with checks, plus an error guide at `/admin/firebase-guide`.
In short:

1. Create a Firebase project (https://console.firebase.google.com/, *Create a project*; Google Analytics is not needed). In it, add an **Android app** with the package name **`com.a42r.smsgateway`**; skip the SDK screens of that wizard.
2. Download its `google-services.json` (gear icon → *Project settings* → *General* → *Your apps*) and load it in step 1 of the wizard, then *Save client options*.
   The server hands these four public values to each phone when it pairs, so you do **not** rebuild the app.
3. Create a **service-account key**: gear icon → *Project settings* → *Service accounts* → *Generate new private key* (or the Google Cloud console route the wizard shows if that button is disabled).
   Upload or paste the downloaded JSON in step 2 and press *Validate and store*. It stays on your server, encrypted.
4. Step 3 checks the whole chain: you are done when it shows **Configured: yes**. The Cloud Messaging API is normally already enabled in a new project; the guide says how to check.
   Never share or commit these files.

### 3. Google sign-in (optional)

Passwords always work. To also offer *Sign in with Google* using the same Firebase project: **Settings → Authentication** (`/admin/auth`) is a six-step guide
(step 4: enable the Google provider, add your domain to Firebase's authorised domains, paste the Web app config; step 3: signup rules; step 6: phone sign-in). Google sign-in needs a small reverse-proxy rule for the login page,
which step 5 of that page generates for you and [docs/self-hosting.md](docs/self-hosting.md#login-security-setup-also-in-the-app-settings-authentication) explains. Skip it if you only want passwords.
Each account links its Google accounts under **Account security** (an invitation accepted with Google is linked automatically). Step 3 can then
**require Google sign-in**: users with a linked Google account sign in with Google only and local signup closes; administrators always keep
the password form at `/admin/login`.

### 4. Email (recommended)

**Settings → Email (SMTP)** (`/admin/email`, or `SMTP_*` in `.env`) enables emailed invitations, verification, authenticator recovery and "Forgot password?"; the Settings
overview marks it as needing setup until it is done. Send yourself the test email from that page. Without email the server still works: you copy
invitation links by hand (next step). See [docs/self-hosting.md](docs/self-hosting.md#outgoing-email-smtp).

### 5. Create your user account

Still as the administrator, open **Users**, press the *Create or invite a user* icon (a person with a plus), fill in *Invite someone* with role **User**
and press *Create the invitation*. With email configured the invitation is emailed; without it the page shows a one-time link: copy it, open it in a
**private window** (you are still signed in as admin in this one), choose a password, and you are signed in as the new user. Use that user for every
step below.

### 6. Install the Android app and pair the phone

1. On the phone, download `sms-gateway-<version>-<code>.apk` from the [latest release](https://github.com/githuba42r/sms-gateway/releases/latest) and install it (allow *install unknown apps* for your browser/file manager once).
   Verify the signing certificate SHA-256 shown in the release notes if you like.
2. In the web app (user account) open **Devices** and press **Pair a new device** (or go to `/devices/pair`): a QR code and an 8-character code appear, valid 15 minutes.
3. In the app choose *Scan QR code* (or *Pair with host and code* and type `sms.example.com` and the code). Allow the phone permission Android asks for (the app uses it to read the SIM numbers; declining pairs without them), check the server and Firebase project in *Pair with this server?*, and press *Pair*.
   The Devices page shows the new phone at once.
4. The app then opens its **Setup checklist**: allow *Send SMS* and *Receive SMS*, *Phone and SIM information*, *Notifications*, and set Battery to **Unrestricted**
   (otherwise Android may delay the phone for hours). If Android greys out the SMS permission, see Troubleshooting below.
5. Send yourself a test text from **Messages**. On **Devices**, the *Probe* button checks the push path (status turns *online* within about 15 seconds).

Details, optional permissions (contacts, MMS) and more troubleshooting: [docs/android.md](docs/android.md).

### 7. API tokens and webhooks (for your own software)

As the user, open **API tokens** and fill in *Create a token* (scopes `send` and/or `read`, optionally *Restrict to device*). The token is shown once: copy it.

```bash
curl -X POST https://sms.example.com/api/v1/messages \
  -H "Authorization: Bearer smsgw_XXXXXXXX" -H "Content-Type: application/json" \
  -d '{"to":"+61412345678","text":"hello from curl"}'
```

The answer is `202 {"jobs":[{"id":"...","state":"queued",...}]}`; follow a job with `GET /api/v1/messages/<id>` (scope `read`). Numbers without a
`+` country code are read in `DEFAULT_REGION` (`AU` unless you change it in `.env`).

Webhooks (signed with HMAC, retried, with a delivery log) are under **Webhooks**: the receiver URL must be `https` on a public address, and the
signing secret is shown once. Everything is documented in [docs/api.md](docs/api.md) ([webhook format and verification](docs/api.md#webhook-format-and-verification)).

### 8. Browser extensions

Chrome and Firefox store listings are coming; until then use `sms-gateway-chrome-<version>.zip` / `sms-gateway-firefox-<version>.zip` from the release page
(or build them: `cd extension && ./build.sh chrome`, or `./build.sh firefox`; needs `zip`).
Chrome: unzip the package, open `chrome://extensions`, turn on *Developer mode*, *Load unpacked* and pick the unzipped folder.
Firefox (128 or newer): `about:debugging` → *This Firefox* → *Load Temporary Add-on* and pick the zip; a temporary add-on is removed when Firefox restarts, until the signed store version exists.
Open the extension, **enter your server address** (https only), and sign in: your browser opens your server's own sign-in page (password, Google or phone approval) and a consent screen, then the
extension receives a token that works only from that browser and can only send/read messages and read contact names. Revoke it any time under **API tokens → Extension tokens**. See [extension/README.md](extension/README.md).

### 9. The project website (optional)

`website/` is a static site (overview, privacy, terms); any static host will do. Deployment of the official one is in [docs/releasing.md](docs/releasing.md).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The app says **"Cannot reach the server"** when pairing | The phone needs `https://` with a certificate from a public CA (Let's Encrypt is fine); self-signed, private-CA and `http://` servers cannot pair. Check `curl https://sms.example.com/healthz` from outside your network and that `PUBLIC_URL` is exactly that address. |
| The app says **"This server has no push (Firebase) setup yet"**, or a send answers `503 push_unavailable` | Step 2 is not finished: as the admin, complete all three steps of *Settings → Push messaging (FCM)* until it shows *Configured: yes*, then create a **new** pairing code. |
| As the admin you see no Devices, Messages or API tokens (the API answers `403 admin_cannot_use_user_features`) | By design: the admin only manages the server. Create a user account (step 5) and sign in with it. |
| Android greys out the SMS permission ("restricted setting") | Android 13+ blocks it for apps installed from a file. Open *App info* for SMS Gateway, the three-dot menu (top right), *Allow restricted settings*, then allow the permission again from the app's Setup checklist. More in [docs/android.md](docs/android.md#sms-permission-permanent-denial-and-restricted-settings). |
| A send answers `409 no_connected_device` / `device_not_connected`, or the phone shows *stale* / *unreachable* | No phone is paired, or it has not checked in. In the app: *Menu → Server and pairing → Ping and verify* (a `401` usually means the phone's clock is wrong: set date and time to automatic), and set Battery to *Unrestricted* in the Setup checklist. Then press *Probe* on the Devices page. See [docs/android.md](docs/android.md#troubleshooting-status-stale-or-unreachable). |

## Operating it

Backups, upgrades, key rotation, limits and the security checklist are in [docs/self-hosting.md](docs/self-hosting.md). Removing a phone and what is wiped: [docs/device-removal.md](docs/device-removal.md).
Contacts sync and two-way editing: [docs/contacts.md](docs/contacts.md).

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

Run each block from the repository root.

```bash
# server (Python 3.11.10 or newer)
cd server && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                    # SQLite; set TEST_DATABASE_URL for PostgreSQL / MariaDB
node --test tests/web/js            # web-app unit tests (Node 20+)
```

```bash
# extension
cd extension && node --test tests && ./build.sh chrome && ./build.sh firefox
```

```bash
# android (JDK 17, Android SDK 36)
cd android && ./gradlew testDebugUnitTest lintDebug assembleDebug
```

Releases are cut by tagging; GitHub Actions builds the signed APK, the image, the extension packages and the release, and deploys the official server: see [docs/releasing.md](docs/releasing.md).
