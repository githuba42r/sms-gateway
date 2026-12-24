# Self-hosting SMS Gateway

You run the server; your Android phone sends and receives the SMS. Every server is independent: it talks to Firebase
Cloud Messaging (FCM) itself using a Firebase project that you create (see [Firebase](#firebase-push)). There is no relay
or shared service.

API details are in [api.md](api.md). Contents: [Quick start](#quick-start) | [Configuration](#configuration) |
[Reverse proxy](#reverse-proxy-and-tls) | [Firebase](#firebase-push) | [Without Firebase](#running-without-firebase) |
[SMTP](#outgoing-email-smtp) | [Pairing a phone](#pairing-a-phone) | [Backups](#backups-and-restore) | [Upgrades](#upgrades) |
[Key rotation](#key-rotation) | [Limits](#limits) | [Security checklist](#security-checklist)

## Quick start

Requirements: Docker with the compose plugin, a DNS name and TLS (see the proxy section), and an Android phone.

```bash
cd server
cp .env.example .env            # edit PUBLIC_URL (and anything else you need)
docker compose -f docker-compose.example.yml up -d --build
docker compose -f docker-compose.example.yml logs -f      # wait for "listening on 0.0.0.0:8080"
curl http://127.0.0.1:8080/healthz                         # {"ok":true,...}
```

1. **Create the administrator.** Open `PUBLIC_URL/setup` (the first request to `/login` links to it). Choose a username and a
   password (8-1024 characters). `/setup` works exactly once and returns 404 afterwards. Do this before exposing the server
   widely: whoever reaches `/setup` first becomes the administrator. Until it is done the server offers nothing else: every
   page redirects to `/setup` (there is no login form), and login/signup/link endpoints answer `409 setup_required`.
   **The administrator manages the server only** (users and their devices as metadata, Firebase/FCM, authentication and email
   settings, audit log) and cannot register phones, send messages, or create API keys or webhooks. To use the gateway
   yourself, also create a normal **user** account (invite one under *Users*, or sign up if signup is enabled) and register
   your phones there. One person who needs both keeps two accounts.
2. **Optional two-factor.** Signed in, open *Security* (`/account/security`) to enrol an authenticator app (TOTP). You get
   one-time recovery codes; keep them. Without a verified email address (and SMTP), recovery codes or an administrator
   or the CLI are the only ways back in after losing the authenticator.
3. **Configure push** (Firebase, below), then pair a phone.

Forgot the administrator password, or locked out? Reset it from the host, with no server login needed:

```bash
docker compose -f docker-compose.example.yml exec smsgw python -m smsgw admin reset-password <username>
# prompts twice for the new password; --stdin reads one line from stdin for scripts
docker compose -f docker-compose.example.yml exec smsgw python -m smsgw admin list
docker compose -f docker-compose.example.yml exec smsgw python -m smsgw admin disable-totp <username>
docker compose -f docker-compose.example.yml exec smsgw python -m smsgw admin enable <username>
```

`admin enable <username>` is the recovery for a **blocked, disabled or rejected administrator** (for example two administrators
blocked each other, or the only one was blocked before the guard existed). It refuses unknown accounts and accounts that are not
administrators, uses the same guarded write path as the console and records `user.enable` (`via=cli`) in the audit log. The
console itself never lets the last active administrator be blocked, rejected, demoted or deleted, even when two administrators
act at the same instant (the check, the change and the audit entry are one transaction serialised on a lock row).

The CLI opens the database directly with the server's environment, so it must run inside the container (or with the same
environment) and as the same user. It names the database it opened on stderr. It clears the account lockout, but **does not
end existing browser sessions** (cookie sessions are stateless; to invalidate them all you would have to replace the master key,
which makes stored data unreadable, so do not). `admin create <username>` makes the first administrator without the web page
(`--init` for a brand-new empty database).

Use the Postgres variant instead with `docker-compose.postgres.example.yml` (set `POSTGRES_PASSWORD` in `.env`; it is placed
into a URL, so use only letters, digits and `-_.~`, or percent-encode other characters). The commands below show the SQLite
compose file; with Postgres pass `-f docker-compose.postgres.example.yml` instead.

`/healthz` reports the server version: from `version.properties` in a source checkout, otherwise the installed package
version. Stamp an image with `docker build --build-arg SMSGW_VERSION=1.2.3 server` (compose: `SMSGW_VERSION=1.2.3 docker compose ... build`);
without it the version of `pyproject.toml` is reported.

Plain Docker, without compose:

```bash
docker build -t smsgw server
docker run -d --name smsgw --restart unless-stopped -p 127.0.0.1:8080:8080 \
  -e PUBLIC_URL=https://sms.example.com -v smsgw-data:/data smsgw
```

The image runs as an unprivileged user (uid 10001). If you bind-mount a host directory on `/data`, `chown 10001` it and keep
it mode 0700. The image has a `HEALTHCHECK` on `/healthz`.

## Configuration

All settings are environment variables; `server/.env.example` lists every one with its default and a comment. The ones that
matter on day one:

| Variable | Default | Notes |
|---|---|---|
| `PUBLIC_URL` | required | Public base URL. Used in QR codes and every emailed link; never inferred from the Host header. Use `https://`. |
| `DATABASE_URL` | `sqlite:////data/smsgw.db` in the image | SQLAlchemy URL. Postgres: `postgresql+psycopg://user:pw@host/db`, MySQL: `mysql+pymysql://...` |
| `MASTER_KEY_FILE`, `SERVER_KEY_FILE` | `/data/master.key`, `/data/server.pem` | Created on first start with mode 0600. |
| `IDENTITY_PROVIDER`, `FIREBASE_PROJECT_ID` | `local`, unset | Defaults only. With `IDENTITY_PROVIDER=firebase` and a project id (this variable, or one saved in the admin UI) Google sign-in is **on by default** until an administrator saves a choice on the Authentication page; it still needs a complete Web app config, entered there or in the legacy settings key `firebase_web_config` (read as a validated fallback). `FIREBASE_PROJECT_ID` alone does not switch it on. Otherwise Google (Firebase) sign-in is switched on and configured at run time under *Settings, Authentication* (`/admin/auth`: project id and the Web app config; no restart). The Firebase JS SDK is vendored in the repository (`server/tools/vendor_firebase.sh` rebuilds it); the page shows a warning if it is missing. Local username/password sign-in cannot be turned off. |
| `SIGNUP_ENABLED`, `SIGNUP_REQUIRES_APPROVAL` | `false`, `true` | Defaults for the signup policy, which is editable at run time on `/admin/auth`. Anonymous signup is off by default; invite users from *Users* instead. |
| `ALLOW_PRIVATE_WEBHOOKS` | `false` | See the security checklist. |
| `TRUST_PROXY` | `false` | See the reverse proxy section. |
| `FCM_SERVICE_ACCOUNT` | unset | Path to a service-account JSON; the admin page can store the key in the database instead. |
| `SMTP_*` | unset | See the SMTP section. |

## Reverse proxy and TLS

Run the server on loopback (the compose files publish `127.0.0.1:8080`) and terminate TLS in a reverse proxy. Phones and
browsers must reach `PUBLIC_URL`. Websockets are **not** needed (the web app polls); plain HTTP/1.1 proxying is enough.

- Set `TRUST_PROXY=true` **only** when a proxy you control is the sole way to reach the server and it overwrites
  `X-Forwarded-For` and `X-Forwarded-Proto` (the server trusts exactly one hop). With it, rate limits and logs see the
  real client IP. If the port is reachable directly or the proxy appends client-supplied headers, leave it `false`,
  otherwise clients can spoof their address and sidestep rate limits.
- **Do not log request paths for `/invite/`, `/verify-email/` and `/totp/recover/`.** Those URLs carry one-time tokens
  (invitation, email verification, authenticator recovery). A token in an access log is usable until it expires or is used.
  Either disable access logging for those prefixes or log only the first path segment. Also keep request bodies out of logs.
- Forward the `Host` header. Request size limits of a few hundred kB are plenty.

Caddy (automatic HTTPS):

```caddyfile
sms.example.com {
    @tokens path /invite/* /verify-email/* /totp/recover/*
    log_skip @tokens
    reverse_proxy 127.0.0.1:8080
}
```

nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name sms.example.com;
    # ssl_certificate / ssl_certificate_key ...

    # one-time-token pages: no access log
    location ~ ^/(invite|verify-email|totp/recover)/ {
        access_log off;
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;      # overwrite, do not append
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Cloudflare Tunnel and similar work too; keep `TRUST_PROXY=false` unless you know exactly which header carries the client IP
and that it is the only path in.

## Firebase (push)

Sending needs FCM: the server cannot make a phone fetch a job otherwise. The signed-in administrator does the whole setup on
one page, **`/admin/fcm`** (Push messaging settings), in two steps. Firebase hands out two JSON files that look alike; each goes
into its own step. Extra detail and an error table are at `/admin/firebase-guide`. Google changes console wording over time; the
file field names are stable and the forms validate what you give them.

1. **Step 1: client options (public) from `google-services.json`.** Firebase console, gear icon, Project settings, *General*
   tab, *Your apps* card, select the Android app, press the *google-services.json* button. No Android app listed? Press *Add
   app*, Android, package name `com.a42r.smsgateway`, and skip the remaining wizard screens. On `/admin/fcm` choose the file
   under *Load from google-services.json* (it is read in your browser; only the four values are used), review the fields and
   press *Save client options*. Done when the page says "Client options saved, project <id>". The values are handed to each
   phone at pairing, so the phone app talks to your project, not anyone else's.
2. **Step 2: service-account key (SECRET), the file the server uses to send.**
   Route A: Firebase console, gear icon, Project settings, *Service accounts* tab, *Firebase Admin SDK* section, scroll below the
   code snippet to *Generate new private key*, then *Generate key*. (The link on the right showing "N service accounts" opens
   Google Cloud's list; it is not the download.)
   Route B, if the button is missing, greyed out or says key creation is disabled: Google Cloud console, IAM & Admin, Service
   Accounts, click the account whose email starts `firebase-adminsdk-`, *Keys* tab, *Add key*, *Create new key*, JSON, *Create*.
   If neither works the organisation policy `iam.disableServiceAccountKeyCreation` blocks key creation (an organisation admin
   must lift it) or your Google account lacks permission (it needs Owner or Service Account Key Admin).
   Paste or upload the downloaded JSON under *Service-account key* and press *Validate and store*: the server validates it by
   minting a token with Google, stores it encrypted and never shows it again. Done when "Validated, Google accepted the key" shows
   and the box becomes a read-only summary with *Re-initialise* and *Reset*. Pasting the wrong file (google-services.json, an
   OAuth client secret) gets a targeted message and nothing is stored.

The whole setup is done when **Status: Configured: yes** and *Re-initialise* ends with a tick. Pairing a phone to try a real
send comes later, with the Android app. Usually skippable: IAM role for a dedicated service account
(`roles/firebasecloudmessaging.admin`, never Owner/Editor), API-key restrictions/SHA-1, and checking the Firebase Cloud
Messaging API (V1) is enabled (new projects normally have it on); see "Advanced" on those pages.

Never commit either file: `.gitignore` excludes `*google-services*.json`, `*firebase-adminsdk*.json` and `*service-account*.json`.

`FCM_SERVICE_ACCOUNT=/path/to/file.json` is an alternative to uploading; an uploaded key takes precedence. The service-account
key is a secret: treat it like the master key.

## Running without Firebase

Everything except waking phones works: the web app, accounts, API tokens, webhook management, stored messages, search.
`POST /api/v1/messages` returns `503 push_unavailable`, probing and resync fail the same way, and pairing QR codes carry no
client options (so a phone cannot register for push). The admin pages show a "push not configured" banner. Configure
Firebase when you want to send.

## Outgoing email (SMTP)

Optional but recommended. With SMTP configured: signups must verify their address (24 h link), invitations are emailed (7 days),
users can change their email, and a locked-out TOTP user can recover by an emailed link (30 minutes). Without it: signups skip
verification, an administrator copies the invitation link from the *Users* page (`/admin/users`) and sends it by hand, and email recovery is
unavailable.

Configure with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_SECURITY` (`starttls` default, `ssl`,
`none`), or on `/admin/email` (those saved settings override the environment as a whole and the password is stored encrypted).
Send a test mail from that page. Credentials over `SMTP_SECURITY=none` to a non-local host are refused unless
`SMTP_ALLOW_INSECURE_AUTH=true` (do not). Mail goes through an outbox driven by the scheduler, so it can arrive ~15 s late and only
while the server is running.

There is no self-service "forgot password" flow: an administrator resends an invitation for not-yet-accepted accounts, and
for active users the host-side CLI `admin reset-password` is the only reset path today.

## Pairing a phone

1. Install the Android app. It is distributed as an **APK from the project's GitHub releases**, not through Google Play
   (Play restricts the SMS permission to default SMS apps). Allow installing from your browser/file manager, and disable
   battery optimisation for the app (the Devices page shows a warning when it is not exempt).
2. In the web app open **Devices, Pair** (`/devices/pair`). A QR code and an 8-character one-time code appear, valid 15 minutes.
3. In the app scan the QR (or type the code). The phone registers, receives its credentials and shows up under Devices.
   Grant SMS permissions when asked.
4. Optionally set a default device and SIM; use *Probe* to test the push path.

Unpairing from the web app revokes the device and fails its queued jobs.

## Backups and restore

Back up **three things together**:

1. **The database** (`/data/smsgw.db` for SQLite, or a `pg_dump`/`mysqldump` of your database).
2. **The master key** `/data/master.key` (32 bytes). Messages, recipient numbers, webhook secrets, the stored Firebase key,
   TOTP secrets and the cookie-session key are encrypted under it. **If you lose the master key, stored data cannot be recovered
   and every user, session, webhook and phone pairing breaks.** A backup of the database without the key is useless.
3. **The server key** `/data/server.pem`. Phones verify job manifests against its public half (embedded at pairing). If it is lost
   a new one is generated at the next start and **every phone must be re-paired**.

Keep the key files out of the same place as casual database dumps, mode 0600, ideally encrypted at rest.

SQLite (consistent copy while running):

```bash
docker compose -f docker-compose.example.yml exec smsgw python - <<'PY'
import sqlite3
src = sqlite3.connect("/data/smsgw.db"); dst = sqlite3.connect("/data/backup.db")
src.backup(dst); dst.close(); src.close()
PY
docker compose -f docker-compose.example.yml cp smsgw:/data/backup.db ./smsgw-$(date +%F).db
docker compose -f docker-compose.example.yml cp smsgw:/data/master.key ./master.key.bak
docker compose -f docker-compose.example.yml cp smsgw:/data/server.pem ./server.pem.bak
docker compose -f docker-compose.example.yml exec smsgw rm /data/backup.db    # do not leave a plaintext copy in the volume
```

Store the copied files somewhere access-controlled: the database is readable by anyone who also gets `master.key`.

Postgres: `docker compose -f docker-compose.postgres.example.yml exec db pg_dump -U smsgw smsgw > smsgw.sql`, plus the two key files from the `smsgw-data` volume.

**Restore:** stop the stack, put the database (or `psql < smsgw.sql` into an empty database) and both key files back, make sure
the key files are mode 0600 and owned by uid 10001, then start the server. Run a single instance only. Test restores
occasionally on a scratch host.

## Upgrades

Migrations run automatically on every start (a database from a newer version will not start with older code).

1. Take a backup (above), including the key files.
2. `git pull`, `docker compose -f docker-compose.example.yml up -d --build`.
3. Check the logs for `Running upgrade ...` lines and `/healthz`.

Important:

- **Single-process first boot / upgrade.** Migrations are not serialised across processes. Never start a second server (or
  `--scale`) against the same database during a first boot or upgrade; let the one container finish migrating.
- The CLI does **not** migrate by default: against a database whose schema is behind it refuses with a message. `--migrate`
  applies pending migrations from the CLI (`python -m smsgw admin list --migrate`); `admin create --init` also creates the schema
  of a new empty database. Use these deliberately, since they change the database.
- Downgrading is not supported; restore the pre-upgrade backup.

## Key rotation

There is no master-key rotation tool. Replacing `master.key` makes everything encrypted under it unreadable (messages, webhook
secrets, TOTP, the stored Firebase key) and signs every user out. If the key leaks, treat it as a full reset: new key and an
empty database (or export what you need first), recreate webhooks, re-enrol TOTP, re-upload the Firebase key. Rotate the
**server key** by deleting `server.pem` and restarting (all phones then need re-pairing). Rotate Firebase credentials from
Google, then upload the new JSON on `/admin/fcm`. API tokens and webhook secrets can be revoked and recreated at any time.

## Limits

- **One server process.** Run exactly one container, one worker. The rate limiter (login, signup, pairing, send) is
  in-process: with several processes each gets its own counters, and a limit is multiplied accordingly. The built-in scheduler
  (webhook delivery, probes, offline detection, email outbox, expiry) takes a database lease so two schedulers will not
  overlap, but nothing else is designed for multiple processes. Restarting loses rate-limit counters (harmless).
- **Throughput.** The built-in server is waitress with its default threads; this is a personal/small-team gateway, not a
  bulk-SMS platform. Webhook delivery is sequential (30 s budget per 15 s tick) so one slow endpoint can delay others.
- **Databases.** SQLite is the default and fine for one phone or a few; a single writer, back up with the SQLite backup API.
  PostgreSQL 16 and MySQL/MariaDB are supported (CI runs the test suite against Postgres 16 and MySQL 8). The server image
  includes both drivers.
- Messages are kept until you delete the database; there is no automatic message expiry. Webhook delivery logs are pruned after
  14 days. Search covers the last 90 days.
- Delivery is at-most-once: if a phone does not report a leased job in `LEASE_S` the job becomes `unknown` and is not re-sent.

## Security checklist

- [ ] `PUBLIC_URL` is `https://` and the server is only reachable through your TLS proxy (publish the port on `127.0.0.1`).
- [ ] `TRUST_PROXY=true` only if a trusted proxy overwrites `X-Forwarded-*`; no direct access to the port.
- [ ] `/setup` done immediately after first start; confirm it now returns 404.
- [ ] Key files mode **0600**, directory 0700, owned by the container user; the server refuses a master key readable by
      group/others. Back them up separately from database dumps.
- [ ] Signup: leave `SIGNUP_ENABLED=false` unless you want public registration; if enabled keep
      `SIGNUP_REQUIRES_APPROVAL=true`. Prefer invitations.
- [ ] `ALLOW_PRIVATE_WEBHOOKS=false`. When true, webhooks may call `http://` URLs and private/loopback/link-local addresses
      (internal services, cloud metadata endpoints). Enable only for a single-tenant server you fully trust.
- [ ] Know what disabling does: blocking a user (*Users*, `/admin/users`) locks their browser sessions, API tokens, paired
      phones and webhooks immediately (pending webhook deliveries are failed as `owner_disabled`, queued messages are failed, no
      push is sent). Their data is kept; approving the account again restores access, but failed deliveries and jobs are not revived.
- [ ] Administrators enable TOTP; recovery codes stored offline.
- [ ] Reverse proxy does not log `/invite/`, `/verify-email/`, `/totp/recover/` URLs or request bodies.
- [ ] API tokens: use the narrowest scope (`read` or `send`) and bind to a device where possible; revoke unused ones.
- [ ] The Firebase service-account key is a secret; restrict its IAM role to FCM sending.
- [ ] `.env` is not committed, no secrets in compose files (compose `.env` holds `POSTGRES_PASSWORD`).
- [ ] Container runs a single instance; image is rebuilt periodically for base-image security updates.
- [ ] Message content is readable by the server (no end-to-end encryption); anyone with the database *and* master key can read it.

## Administration console (roles)

Two roles with **disjoint** abilities. The *admin* navigation has exactly two entries:

- **Users** (`/admin/users`): one list of local and Google ("cloud") accounts with type, role, status, two-factor, device
  count and last-seen; filters (type, status including *Pending approval* and *Invited*, search); approve/reject, invite
  (create), block/unblock, delete (typed confirmation, cascades), and per-user details with the devices (name, status, last
  heartbeat, app version, battery, number of SIMs) where a device can be blocked, unblocked or removed. A header strip shows
  counts and whether push, Google sign-in and email are configured. `/admin/accounts` redirects here.
- **Settings** (`/admin/settings`): *Push messaging (FCM)* (with the Firebase guide), *Authentication* (Google sign-in via
  Firebase, signup policy), *Email (SMTP)* and the *Audit log* (latest 200 administrator actions).

Administrators never see message content, SIM numbers, webhook URLs or secrets, API-token values or pairing codes. Blocking
a user stops their sessions, API tokens, phones, webhooks and queued jobs immediately and can be undone; blocking a device
refuses the phone (its queued jobs fail with `device_blocked`) until unblocked. Administrators cannot block or delete
themselves. Every administrator mutation is recorded in the audit log without secrets or setting values.

### Login security setup (also in the app: Settings, Authentication)

The same instructions, with the exact click paths and live "You're done when" lines, are on **Settings, Authentication**
(`/admin/auth`); error help is on **Settings, Push messaging (FCM), Firebase guide** (`/admin/firebase-guide#login-security`).
Summary:

1. **Local sign-in** is always on and cannot be turned off from the UI. The first administrator is made on `/setup`; users
   choose a password on signup or an invitation link. Lost administrator password: `admin reset-password <username>`; blocked
   administrator: `admin enable <username>` (both via `docker compose exec`, see above). 5 wrong passwords lock an account for
   15 minutes.
2. **Two-factor (TOTP)** is opt-in per local account at `/account/security`: scan the QR code in an authenticator app, confirm
   with a code, keep the 10 recovery codes (shown once). Lost authenticator: a recovery code, or an emailed recovery link
   (needs SMTP), or an administrator with `admin disable-totp <username>` / *Disable 2FA* on the Users page. Administrators see
   only on/off, never secrets or codes.
3. **Signup policy**: signup on/off and "new accounts need administrator approval" (applies to Google users too). With signup
   off, invite from Users; without SMTP nothing is emailed, so copy the one-time link shown after creating the account.
4. **Google sign-in via Firebase Authentication (optional; separate from push, the same project may serve both).** In the
   Firebase console: Build, Authentication, *Get started*, *Sign-in method* tab, Google, Enable, choose a project support email,
   Save. Gear icon, Project settings, General, *Your apps*, add a **Web** app (the `</>` icon) and copy its `firebaseConfig`
   values (`apiKey`, `authDomain`, `projectId`, `appId`, optional `messagingSenderId`) into the Authentication form. This Web API
   key is **not** the Android key `current_key` of `google-services.json`. Authentication, Settings, **Authorized domains**,
   add the host name this server is served from (`localhost` is there by default; anything else must be added or sign-in fails
   with `auth/unauthorized-domain`). Tick *Enable Google sign-in* and save: the login page then shows **Sign in with Google**.
   A Google user is created under the signup policy; a Google email never links to an existing active local account; an
   administrator-invited account links through its verified email. Console wording changes over time, the config field names
   do not.
5. **Login-page security policy (open decision).** `/login` runs under a strict Content-Security-Policy. When Google sign-in is on
   it additionally allows `connect-src https://identitytoolkit.googleapis.com https://securetoken.googleapis.com
   https://www.googleapis.com` and `frame-src https://<authDomain> https://accounts.google.com` (that page only; scripts stay
   `'self'`, the SDK is served from this server, never from a CDN). Firebase's popup flow also loads
   `https://apis.google.com/js/api.js`, which the strict `script-src 'self'` blocks, so **Google popup sign-in may fail** in the
   browser (console: *Refused to load the script 'https://apis.google.com/js/api.js'*). Whether to append that one host to
   `script-src` on `/login` only (one directive in the `after_request` hook in `smsgw/api/web.py`) is **an open decision for the
   operator**; it has not been made and nothing has been loosened. Local sign-in is unaffected. The popup is opened from the
   click itself (the Firebase config is fetched and the SDK initialised when the page loads), which is what Safari and strict popup
   blockers require (not yet verified in a real browser).

The SDK bundle is vendored: `server/tools/vendor_firebase.sh` rebuilds it from a pinned `package-lock.json` (`npm ci`), and
`server/tools/vendor_firebase.sh --check` verifies that a rebuild matches the recorded SHA-256. Third-party notices are in
`firebase.LICENSE` and at the end of the bundle.
