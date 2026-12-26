# Self-hosting SMS Gateway

You run the server; your Android phone sends and receives the SMS. Every server is independent: it talks to Firebase
Cloud Messaging (FCM) itself using a Firebase project that you create (see [Firebase](#firebase-push)). There is no relay
or shared service.

API details are in [api.md](api.md). Contents: [Quick start](#quick-start) | [Configuration](#configuration) |
[Reverse proxy](#reverse-proxy-and-tls) | [Firebase](#firebase-push) | [Without Firebase](#running-without-firebase) |
[SMTP](#outgoing-email-smtp) | [Pairing a phone](#pairing-a-phone) | [Backups](#backups-and-restore) | [Upgrades](#upgrades) |
[Key rotation](#key-rotation) | [Limits](#limits) | [Security checklist](#security-checklist)

## Quick start

Requirements: Docker with the compose plugin, a DNS name and TLS from a public CA (see the proxy section; ports 80 and 443 open), and an
Android phone with Android 8.0 or newer and Google Play services.

This page builds the image from source with `docker-compose.example.yml`. To run the published image instead use
`docker-compose.image.example.yml` (same service name `smsgw`, no `--build`), and pass that file to every `docker compose -f` command below.

```bash
cd server
cp .env.example .env            # edit PUBLIC_URL (and TRUST_PROXY=true behind your reverse proxy)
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
2. **Optional two-factor.** Signed in, open *Account security* (the shield icon next to your name, `/account/security`) to enrol an authenticator app (TOTP). You get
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
environment) and as the same user. It names the database it opened on stderr. It clears the account lockout and **signs out every browser
session** of that account (each account has a session epoch the cookie must match; `reset-password` bumps it). Users can also
change their own password and "Sign out other sessions" on *Account security* (both end every other browser session). `admin create <username>` makes the first administrator without the web page
(`--init` for a brand-new empty database).

Use the Postgres variant instead with `docker-compose.postgres.example.yml` (set `POSTGRES_PASSWORD` in `.env`; it is placed
into a URL, so use only letters, digits and `-_.~`, or percent-encode other characters). The commands below show the SQLite
compose file; with Postgres pass `-f docker-compose.postgres.example.yml` instead. With plain Docker (below) use
`docker exec -it smsgw python -m smsgw admin ...` (`-it`: the password prompts need a terminal; or `-i` with `--stdin`).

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
| `PHONE_SIGNIN_ENABLED` | `false` | Default for phone-approved sign-in (users approve on their registered phone, number matching). Editable at run time on `/admin/auth`, step 6; it is only offered while push (FCM) is configured. See *Phone sign-in* below. |
| `ALLOW_PRIVATE_WEBHOOKS` | `false` | See the security checklist. |
| `TRUST_PROXY` | `false` | See the reverse proxy section. |
| `FCM_SERVICE_ACCOUNT` | unset | Path to a service-account JSON; the admin page can store the key in the database instead. |
| `SMTP_*` | unset | See the SMTP section. |
| `WAITRESS_THREADS`, `SSE_MAX_STREAMS`, `SSE_MAX_STREAMS_PER_ACCOUNT`, `SSE_MAX_STREAMS_PER_IP`, `SSE_RESERVED_STREAMS` | `32`, `16`, `6`, `8`, `4` | Live updates (see *Live updates* below). Per client address (IPv6: per /64) at most `SSE_MAX_STREAMS_PER_IP` streams; the last `SSE_RESERVED_STREAMS` slots (at most a quarter of `SSE_MAX_STREAMS`) only go to an account that has no stream open yet, so a few busy accounts cannot take them all. Every open browser tab holds one live-update stream, and each stream holds one server worker thread; beyond the caps a new stream gets `429` and that tab falls back to polling. `WAITRESS_THREADS` must be at least `SSE_MAX_STREAMS + 8` (checked at start) so ordinary requests always find a free thread. `SSE_MAX_STREAMS=0` switches live updates off. |
| `SSE_KEEPALIVE_S`, `SSE_MAX_STREAM_S` | `10`, `1800` | Live updates: a `ping` event (and keepalive comment) every `SSE_KEEPALIVE_S` seconds while a stream is idle (1-25; pages count a stream silent for 30 s as down), and the longest a stream stays open before the server ends it and the browser reconnects and resumes (`0` = no limit). |
| `MMS_*`, `LEASE_MMS_S` | see below | MMS (picture messages): see *MMS attachments* below. |
| `CONTACTS_REFRESH_S` | `21600` (6 h) | Periodic contacts refresh: the server rings a phone's "sync contacts" push when its last completed contacts sync is older than this (seconds; `0` = off, otherwise at least `600`). Only active, pushable phones that have synced contacts before; at most once per interval per phone (none while a ring is unanswered or an upload is under way), with a fixed per-phone delay of up to a tenth of the interval (at most 30 min), at most 25 phones a minute; needs push (FCM). The log line `contacts refresh: due=<n> rang=<n> failed=<n>` carries counts only. See docs/contacts.md. |

### MMS attachments

Received and sent MMS attachments are stored **in the database** (table `attachment_blobs`, envelope-encrypted with the
master key like message bodies; names and digests are encrypted too). Backups of the database therefore contain only
ciphertext; keep the master key as safe as for the messages. Attachments follow their message: they go with the message, the
device (removal) and the account. A sweep every 10 minutes deletes uploads that were never sent and anything left unreferenced.

| Variable | Default | Notes |
|---|---|---|
| `MMS_ENABLED` | `true` | `false` switches MMS off server-wide (no attachment storage, no MMS sends; texts still work). |
| `MMS_MAX_ATTACHMENT_BYTES`, `MMS_MAX_ATTACHMENTS` | `2097152` (2 MiB), `10` | One web upload; attachments per sent MMS. The browser shrinks photos to the phone's carrier limit first. |
| `MMS_SEND_FALLBACK_LIMIT` | `307200` (300 KiB) | Size of a sent MMS when the phone did not report its SIM's carrier limit. |
| `MMS_MAX_PART_BYTES`, `MMS_MAX_MESSAGE_BYTES` | `8388608` (8 MiB), `16777216` (16 MiB) | One received part; all parts of one received MMS. Larger parts are not uploaded (shown as not available). |
| `MMS_QUOTA_BYTES` | `1073741824` (1 GiB) | Stored ciphertext per account. Over it, received parts are refused (the text is kept) and uploads get `quota_exceeded`. |
| `MMS_STAGED_TTL_S` | `86400` | An upload that was never sent is deleted after this. |
| `LEASE_MMS_S`, `MMS_SEND_RATE_PER_HOUR` | `600`, `30` | Lease of an MMS send job (download, encode and carrier round trip); MMS sends per account per hour. |

**Storage sizing.** Plan for the quota times the number of active accounts at most; typical carrier MMS are 300 KiB to
1 MiB, so 1,000 received photos are roughly 0.3-1 GB. SQLite works but grows the database file; PostgreSQL or MySQL suits
many users. **MySQL/MariaDB:** the blob column is `LONGBLOB`; `max_allowed_packet` must exceed the largest part
(`MMS_MAX_PART_BYTES` plus ~100 bytes of encryption overhead). The default of 64 MiB (MySQL 8.0, MariaDB 10.6+) is enough;
older MariaDB defaults (16 MiB) are fine with the default 8 MiB cap.

**Reverse proxy body size.** The full nginx and Caddy examples below cap request bodies at 1 MB (1 MiB in Caddy) and
raise the cap on exactly three upload routes: `POST /api/v1/attachments` (MMS attachment, `MMS_MAX_ATTACHMENT_BYTES`,
2 MiB: the proxy allows 3 MiB), `POST /api/v1/device/messages` (the phone's message upload, 8 MiB) and
`PUT /api/v1/device/messages/<id>/parts/<n>` (one received MMS part, `MMS_MAX_PART_BYTES`, 8 MiB): the proxy allows 9 MiB on
both. In nginx these are the `location = /api/v1/attachments` and `location ~ ^/api/v1/device/messages(...)?$` blocks
(each repeats the proxy lines of `location /`); in Caddy the `request_body` directives with the `@attachment_upload`,
`@device_upload` and `@ordinary_body` matchers. If you raise the MMS limits, raise these too. A proxy that refuses a body
answers with its own HTML 413, not the app's JSON. The app enforces its own exact caps on every route either way.

**Server body limit (no proxy, or a proxy without a cap).** The app's server (waitress) refuses any request body larger
than the largest one a route accepts, plus 64 KiB: `max(8 MiB device upload, MMS_MAX_PART_BYTES, MMS_MAX_ATTACHMENT_BYTES)
+ 64 KiB`, 8 MiB + 64 KiB with the defaults. It answers `413` before reading the body when `Content-Length` is larger, and
as soon as a chunked body passes the limit, so an unauthenticated client cannot make it receive and spool a huge body to
disk. The limit follows the MMS settings: raising `MMS_MAX_PART_BYTES` raises it too.

**Invitations and Google sign-in.** Closed signup blocks *anonymous* signups only. An invitation link authorises exactly one
claim, by a password **or by any Google account**: when Google sign-in is ready the invitation page shows the **Google** button
(no Firebase code and no CSP change on that page). It sets a signed, HttpOnly, 10-minute claim cookie (`__Host-smsgw_invite_claim` over https, `smsgw_invite_claim` over plain http; the `__Host-` prefix makes the browser accept it only
as `Secure`, `Path=/` and without a `Domain`, so a sibling site on the same parent domain cannot plant or shadow it;
account id and token row id only, never the link), the login page shows "Accepting the invitation for ph***@example.com", and
the Google login with ANY Google account whose email Google reports as verified activates the invited account and links that
Google user (the Google email does not have to equal the invited address and is not copied over it). The invitation is consumed
atomically at that moment; a resent, revoked, used or expired invitation gives `invitation_expired`. The invited address is
emailed a notice with the masked Google address, and the audit log records `user.invite.accept via=google_claim`. A Google user
with no claim and no email match is still refused while signups are closed (`signup_disabled`, naming their own masked address).
**Accepted risk:** whoever obtains the unused link before the invitee can claim the account, the same trust as setting a password
through the link; revoke or resend a link you think has leaked.

## Reverse proxy and TLS

Run the server on loopback (the compose files publish `127.0.0.1:8080`) and terminate TLS in a reverse proxy. Phones and
browsers must reach `PUBLIC_URL`. Websockets are **not** needed; plain HTTP/1.1 proxying is enough. The web app's live updates
use Server-Sent Events on **one** path, `GET /api/v1/events`, which the proxy must pass through unbuffered and uncompressed (see
*Live updates* below; both full configs contain the block).

- **Browser extension sign-in** (`docs/api.md#extension-oauth`): the user approves it on their registered phone, so it needs
  phone sign-in switched on (Settings > Authentication, step 6) and push messaging configured. Pass `/oauth/phone/*` (start,
  status, cancel, complete; they carry the `X-Login-Secret` header) and `/oauth/token` through unchanged like every other path
  (no auth wall, no caching, no rewriting). The extension signs every API request over the request target
  exactly as it sent it (still percent-encoded), so the proxy must not decode, re-encode or normalise the path or query
  (`proxy_pass http://127.0.0.1:8080;` without a URI part in nginx, plain `reverse_proxy` in Caddy, both as in the full examples
  below), and must pass the `X-Key-Timestamp`, `X-Key-Signature` and `Origin` request headers.
- Set `TRUST_PROXY=true` **only** when a proxy you control is the sole way to reach the server and it overwrites
  `X-Forwarded-For` and `X-Forwarded-Proto` (the server trusts exactly one hop). With it, rate limits and logs see the
  real client IP. If the port is reachable directly or the proxy appends client-supplied headers, leave it `false`,
  otherwise clients can spoof their address and sidestep rate limits.
- **Do not log request paths for `/invite/`, `/verify-email/`, `/totp/recover/` and `/password-reset/`.** Those URLs carry
  one-time tokens (invitation, email verification, authenticator recovery, forgotten password). A token in an access log is
  usable until it expires or is used. Either disable access logging for those prefixes or log only the first path segment.
  Also keep request bodies out of logs. The configs below do not list `/password-reset/` yet: add it as shown in
  [password-reset-log-redaction.md](password-reset-log-redaction.md).
- **Phone numbers and search terms reach the access log too.** The conversation page URL carries the number
  (`/conversation/+61...`), and the web app reads threads, search and contacts with query strings
  (`GET /api/v1/messages?conversation=+61...`, `GET /api/v1/search?q=...`, `GET /api/v1/contacts?q=...`). The copy-ready configs
  below keep those lines (they skip only the token URLs). If your access logs must not hold personal data, log
  `$uri` without the query string (nginx: a custom `log_format` with `$uri` instead of `$request`; Caddy: a `log` block
  with a `filter` that deletes `request>uri` query values), skip `/conversation/` and `/api/v1/` entirely, or keep access
  logs short-lived. The app itself never logs numbers in clear (masked) nor message text.
- Forward the `Host` header. Request size limits of a few hundred kB are plenty.

The two complete, copy-ready configs below are the same text that **Settings, Authentication, step 5** shows in its *nginx* and
*Caddy* tabs (one source file each: `server/smsgw/web/snippets/nginx-full.conf` and `Caddyfile-full`; a test keeps this page
identical to what the app prints). On that page every block has a **Copy** link above it. Both were run in Docker against a live
app: `nginx -t` / `caddy validate` pass; `/login` returns exactly **one** `Content-Security-Policy` header (the replacement), every
other path keeps the app's strict policy; the app sees `X-Forwarded-Proto: https` and an overwritten `X-Forwarded-For`; the
one-time-token paths do not appear in the access log. In both, delete the `/login` block if you do not use Google sign-in. The policy
string contains `<authDomain>`: replace it with the `authDomain` of your Firebase Web app (the app prints it filled in once you
saved step 4). **Two things to remember about this override:** it hard-codes your `authDomain`, so update the proxy whenever
the `authDomain` changes; and it keeps `/login` loosened even after Google sign-in is switched off, so remove the `/login` block
(or the header override) then.

For any other proxy (Traefik, Apache, HAProxy, Cloudflare, ...) the syntax differs, the rule does not: exactly **one**
`Content-Security-Policy` header must reach the browser for `/login`, so the proxy must *replace* the app's header (the *Header-only
reference* tab shows the current and the replacement policy), never add a second one.

### Live updates (Server-Sent Events)

The web app keeps one `GET /api/v1/events` stream open per tab (`text/event-stream`) and refreshes itself when something changes:
a phone pairs (the pairing panel turns into "Paired successfully: <name>"), a device sends a heartbeat or changes status, a device
is removed, contacts finish syncing, a message arrives or a send changes state. Events carry ids and states only (never message
text, numbers, contacts, codes or credentials); the page re-fetches through the normal API. The proxy needs, for that path only:

- **nginx**: `location = /api/v1/events { proxy_pass ...; proxy_http_version 1.1; proxy_set_header Connection ""; proxy_buffering off; proxy_cache off; gzip off; proxy_read_timeout 300s; }`
  (any `proxy_read_timeout` of 60 s or more works: the app writes a keepalive comment and a `ping` event every 10 s). The app
  also sends `X-Accel-Buffering: no` and `Cache-Control: no-cache, no-store, no-transform`.
- **Caddy**: `reverse_proxy ... { flush_interval -1 }` for that path and no compression (`request_header @events -Accept-Encoding`
  in front of `encode`); see the full Caddyfile.
- **Cloudflare** (proxied DNS): works as is. It does not buffer `text/event-stream`, `no-transform` keeps it from compressing the
  stream, and its 100-second idle timeout never fires because of the 10-second keepalive. Do not put a Cloudflare Worker or a
  cache rule on `/api/v1/events`. (Field report, Task 50: behind a Cloudflare Tunnel the stream did not stay up for every
  browser; the page then keeps working through polling, see *If live updates do not arrive* below.)
- **Apache** (`mod_proxy_http`): `<Location /api/v1/events> SetEnv no-gzip 1 </Location>` and `ProxyPass ... flushpackets=on`.

Behaviour worth knowing:

- **Threads.** Each open stream holds one waitress worker thread; `SSE_MAX_STREAMS` (default 16 for the whole server) and
  `SSE_MAX_STREAMS_PER_ACCOUNT` (default 6) cap them, as do `SSE_MAX_STREAMS_PER_IP` (default 8) and the
  `SSE_RESERVED_STREAMS` (default 4) slots kept for accounts with no stream yet; `WAITRESS_THREADS` (default 32) leaves room for everything else. A
  closed tab frees its thread within about a second.
- **Reconnects.** Every event has an `id`; a reconnecting browser sends the last one and gets what it missed from a small
  in-memory buffer (200 events per account), or a `resync` event (it then reloads what it shows) when the gap cannot be filled.
- **One process only.** Events are in-process: run ONE server process (the default) if you want every change to show at once.
  With several processes behind a load balancer a tab only sees changes made through its own process; the pages keep a
  safety poll (60 s while the stream is healthy, 15 s while it is not), so they still catch up.
- **Authorisation.** A browser session or an API token with scope `read` (a device-bound token only sees its device). An
  account that is blocked, disabled or deleted, or a revoked token, ends its streams within 15 seconds. Administrators have no
  event stream (`403`).
- **Strict CSP unchanged.** The stream is same-origin, so the existing policy (`default-src 'self'`, which `connect-src` falls
  back to) already allows it.
- **Health and tuning.** The stream starts with one ~2 KB chunk (padding that gets it past proxies that buffer small
  responses) ending in a `ping` event, and sends `ping` again every `SSE_KEEPALIVE_S` (default 10) seconds while idle. A page
  that received nothing for 30 s counts the stream as down; after 35 s of silence it reconnects (backoff 1 s doubling to 30 s,
  with jitter; reset only once something really arrived). The server ends each stream after `SSE_MAX_STREAM_S` (default
  1800 s, `0` = never); the browser reconnects and resumes from its last event id.

#### If live updates do not arrive

The pages do not depend on the stream: the **pairing panel also polls the code's status every 3 s** (`GET
/api/v1/pairing/<id>`), so "Paired successfully" shows within a few seconds either way, and the **Devices list polls every 15 s
while the stream is down** (every 60 s while it is healthy). So a broken stream costs speed, not function. To find out why it
breaks:

1. **Read the server log.** Every stream logs `live stream opened: account=<first 8 chars> ua=<browser family> resumed=yes|no`
   and `live stream closed: account=... duration=<s> events=<n> reason=<reason>` (`client_disconnect`, `server_cap`,
   `account_blocked`, `token_revoked`, `shutdown`). waitress additionally prints `Client disconnected while serving
   /api/v1/events` for **every** client-side close: on its own that line is normal, only its frequency matters. Healthy: one
   `opened` per open tab and long durations (up to `SSE_MAX_STREAM_S`). Broken: many short streams (`duration` of a few or
   tens of seconds, `reason=client_disconnect`), or `opened` lines with nothing in between for minutes (the page backs off up
   to 30 s between tries).
2. **Test the chain with curl** from outside, with a signed-in session cookie copied from the browser:
   `curl -N -H 'Cookie: session=...' https://<host>/api/v1/events`. Within a second you must see `retry: 3000`, a long blank
   comment line, `: connected` and `event: ping`, then `: keepalive` + `event: ping` every 10 s. Nothing at first and then
   everything at once means something buffers; a cut after a fixed time means an idle or response timeout.
3. **Check each hop:** the proxy block for `/api/v1/events` above (buffering off, gzip off, read timeout >= 60 s; reload the
   proxy after editing it); no compression of `text/event-stream` anywhere (`Content-Encoding` must be absent in the curl
   headers, `curl -sD - -o /dev/null ...`); with Cloudflare: no Worker, cache rule, or "Rocket Loader"-style transformation on
   the path, and for a Cloudflare Tunnel a current `cloudflared` (it must flush `text/event-stream` as it arrives).
4. **Browser:** the stream is a single `events` request of type `eventsource` in the developer tools Network tab; its EventStream
   pane shows the `ping` events every 10 s when it works.

### Full nginx example

Works on every nginx version (tested with nginx 1.22 and 1.27): it uses `listen 443 ssl http2;`, not the `http2 on;` directive that
nginx before 1.25.1 (Debian 12, Ubuntu 24.04) rejects.

```nginx
# =================================================================================================
# SMS Gateway behind nginx: a complete, copy-ready config for a hosted server.
# Save as /etc/nginx/conf.d/sms.example.com.conf (nginx includes that folder inside `http { }`),
# then:   nginx -t && nginx -s reload
#
# WHAT TO CHANGE (everything else can stay as it is):
#   [ ] sms.example.com  -> your own host name, in 6 places: 2 server_name lines, 2 certificate
#                           paths and 2 log paths (the redirect uses $host and needs no change)
#   [ ] certificate paths -> your certificate (certbot: /etc/letsencrypt/live/YOUR-HOST/)
#   [ ] 127.0.0.1:8080   -> where the app listens (the compose files publish 127.0.0.1:8080)
#   [ ] the Firebase authDomain -> appears in the login-page policy below (frame-src). The
#                           Settings -> Authentication page fills in the one you saved in step 4;
#                           otherwise replace the placeholder shown in angle brackets. Without
#                           Google sign-in delete the whole `location = /login { ... }` block.
#   [ ] the app's environment -> PUBLIC_URL=https://sms.example.com   and   TRUST_PROXY=true
#                           (TRUST_PROXY only because this nginx is the ONLY way to reach the app
#                           and it OVERWRITES X-Forwarded-For / X-Forwarded-Proto, as below.)
#   [ ] IPv6             -> delete both `listen [::]:...` lines if this host has IPv6 disabled;
#                           nginx refuses to start when it cannot bind them.
# =================================================================================================

# Do not write the one-time-token URLs (invitation, email verification, authenticator recovery) to
# the access log: a token in a log file is usable until it expires or is used. $request_uri is the
# whole URI, so this also covers anything after the prefix. `map` lives at the top level of this
# file (http context), outside the server blocks.
# Caveat: nginx's error.log can still hold request lines (for example "connect() failed ... request:
# "GET /invite/TOKEN") while the upstream is down. Keep error.log readable by root only, raise its
# level (`error_log ... crit;`) or accept that those lines exist.
map $request_uri $smsgw_loggable {
    default              1;
    ~^/invite/           0;
    ~^/verify-email/     0;
    ~^/totp/recover/     0;
}

# --- Port 80: send everybody to HTTPS ----------------------------------------------------------
server {
    listen 80;
    listen [::]:80;                                    # delete if IPv6 is disabled on this host
    server_name sms.example.com;                       # CHANGE

    access_log /var/log/nginx/sms.example.com.access.log combined if=$smsgw_loggable;   # CHANGE

    # Certificate issuing with certbot --webroot would answer its challenge here, before the
    # redirect, e.g.:
    #   location /.well-known/acme-challenge/ { root /var/www/certbot; }
    # (Not needed with `certbot --nginx` or the standalone mode; delete this comment if unused.)

    location / {
        return 301 https://$host$request_uri;
    }
}

# --- Port 443: TLS, then proxy to the app ------------------------------------------------------
server {
    # `http2` on the listen line works on EVERY nginx version. The separate `http2 on;` directive
    # is only understood from nginx 1.25.1 (Debian 12 has 1.22, Ubuntu 24.04 has 1.24: `nginx -t`
    # fails there). From 1.25.1 the listen form only logs a deprecation warning; once your nginx
    # is that new you may drop `http2` here and add the line `http2 on;` instead.
    listen 443 ssl http2;
    listen [::]:443 ssl http2;                         # delete if IPv6 is disabled on this host
    server_name sms.example.com;                       # CHANGE

    ssl_certificate     /etc/letsencrypt/live/sms.example.com/fullchain.pem;   # CHANGE
    ssl_certificate_key /etc/letsencrypt/live/sms.example.com/privkey.pem;     # CHANGE
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;

    access_log /var/log/nginx/sms.example.com.access.log combined if=$smsgw_loggable;   # CHANGE

    # Request bodies: 1 MB everywhere (the app's own cap for ordinary requests; nginx's default is
    # 1m too, stated here on purpose), so oversized uploads never reach the app. Only the three
    # upload routes further down (MMS attachments, the phone's message upload and its MMS parts)
    # raise it, each in its own location block.
    client_max_body_size 1m;

    # OPTIONAL: HSTS makes browsers refuse plain HTTP for this host for a year. Enable it only once
    # HTTPS works for good (a bad certificate can then no longer be clicked through, and it cannot
    # be undone from the server side before it expires). If you enable it here, enable the same
    # line inside `location = /login` below: add_header in a location REPLACES every add_header
    # inherited from the server block.
    #add_header Strict-Transport-Security "max-age=31536000" always;

    # Login page only: allow Google's sign-in helper script by REPLACING the app's
    # Content-Security-Policy header with the same policy plus https://apis.google.com in
    # script-src. Exactly ONE Content-Security-Policy header must reach the browser (browsers
    # enforce all of them together, so a second one can only narrow, never widen):
    # proxy_hide_header drops the app's header, add_header sends ours. Delete this block if you do
    # not use Google sign-in. A regex-free `location =` wins over `location /`, so /login is
    # matched here and nothing else is.
    location = /login {
        proxy_pass http://127.0.0.1:8080;                          # same address as below
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $remote_addr;           # overwrite, never append
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;

        proxy_hide_header Content-Security-Policy;
        # The policy is ONE long line on purpose: do not wrap it, and copy it exactly.
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' https://apis.google.com; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'" always;
        # Anything you set with add_header in the server block must be repeated here (HSTS note):
        #add_header Strict-Transport-Security "max-age=31536000" always;
        # The app's own X-Content-Type-Options and Referrer-Policy headers pass through untouched.
    }

    # Live updates (Server-Sent Events, GET /api/v1/events): one long-lived response per open
    # browser tab. nginx must pass each event on at once (no buffering, no gzip) and must not
    # close the stream while it is quiet: the app writes a keepalive + ping every 10 s, so any
    # read timeout well above that works. (The app also sends `X-Accel-Buffering: no`, which
    # nginx honours; the lines below make the block work on its own.) Cloudflare in front: leave
    # the stream unbuffered there too; its 100 s idle limit is fine with the 10 s keepalive.
    location = /api/v1/events {
        proxy_pass http://127.0.0.1:8080;                          # same address as below
        proxy_http_version 1.1;
        proxy_set_header Connection        "";                     # no "close" to the app
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $remote_addr;           # overwrite, never append
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 300s;                                   # >= 120 s is enough
        proxy_send_timeout 300s;
    }

    # Upload routes: the only ones that accept more than 1 MB. Each limit is the app's default cap
    # plus a margin; if you raise MMS_MAX_ATTACHMENT_BYTES or MMS_MAX_PART_BYTES, raise it here too.
    # (The app checks its own exact caps either way.) Same proxy lines as `location /` below.
    # Web upload of an MMS attachment (MMS_MAX_ATTACHMENT_BYTES, default 2 MiB):
    location = /api/v1/attachments {
        client_max_body_size 3m;
        proxy_pass http://127.0.0.1:8080;                          # same address as below
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $remote_addr;           # overwrite, never append
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }
    # The phone's message upload (a batch of received messages, up to 8 MiB) and each received
    # MMS part (MMS_MAX_PART_BYTES, default 8 MiB):
    location ~ ^/api/v1/device/messages(/[^/]+/parts/[0-9]+)?$ {
        client_max_body_size 9m;
        proxy_pass http://127.0.0.1:8080;                          # same address as below
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $remote_addr;           # overwrite, never append
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }

    # Everything else: plain proxying, the app's own strict policy stays in force.
    location / {
        proxy_pass http://127.0.0.1:8080;                          # CHANGE if the app listens
                                                                   # elsewhere; it must listen on
                                                                   # 127.0.0.1 only, not publicly
        proxy_http_version 1.1;
        proxy_set_header Host              $host;                  # the app builds links from
                                                                   # PUBLIC_URL and checks the host
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $remote_addr;           # OVERWRITE, not
                                                                   # $proxy_add_x_forwarded_for: the
                                                                   # app (TRUST_PROXY=true) trusts
                                                                   # exactly this one hop
        proxy_set_header X-Forwarded-Proto $scheme;                # browser used https (secure
                                                                   # cookies)
        proxy_read_timeout 60s;                                    # phones long-poll briefly
    }
}
```

### Full Caddyfile

```caddyfile
# =================================================================================================
# SMS Gateway behind Caddy: a complete, copy-ready Caddyfile for a hosted server (Caddy 2.8+).
# Caddy gets and renews the HTTPS certificate by itself and redirects port 80 to HTTPS; there is
# nothing to add for that. Save as /etc/caddy/Caddyfile, then:
#   caddy validate --config /etc/caddy/Caddyfile && caddy reload --config /etc/caddy/Caddyfile
#
# WHAT TO CHANGE:
#   [ ] sms.example.com  -> your own host name (it must resolve to this machine; ports 80 and 443
#                           reachable)
#   [ ] 127.0.0.1:8080   -> where the SMS Gateway listens (loopback only)
#   [ ] the Firebase authDomain -> appears in the login-page policy below (frame-src). The
#                           Settings -> Authentication page fills in the one you saved in step 4;
#                           otherwise replace the placeholder shown in angle brackets. Without
#                           Google sign-in delete the whole `handle /login { ... }` block.
#   [ ] the app's environment -> PUBLIC_URL=https://sms.example.com   and   TRUST_PROXY=true
#                           (Caddy overwrites X-Forwarded-For and X-Forwarded-Proto for the app,
#                           which is what TRUST_PROXY needs; the app must not be reachable except
#                           through Caddy.)
# =================================================================================================

# CHANGE the host name on the next line:
sms.example.com {
	# Do not write the one-time-token URLs (invitation, email verification, authenticator
	# recovery) to the access log: a token in a log file is usable until it expires or is used.
	# `log_skip` needs Caddy 2.8 or newer. On Caddy 2.7 and older it is called `skip_log` (an
	# alias of the same directive, `skip_log @tokens`); if `caddy validate` rejects log_skip,
	# use that spelling.
	@tokens path /invite/* /verify-email/* /totp/recover/*
	log {
		output stdout
	}
	log_skip @tokens

	encode zstd gzip

	# Request bodies: 1 MiB everywhere (the app's own cap for ordinary requests), so oversized
	# uploads never reach the app. Only the upload routes accept more; each limit is the app's
	# default cap plus a margin. If you raise MMS_MAX_ATTACHMENT_BYTES or MMS_MAX_PART_BYTES, raise
	# it here too (the app checks its own exact caps either way).
	#   /api/v1/attachments: web upload of an MMS attachment (default 2 MiB)
	#   /api/v1/device/messages: the phone's message upload (a batch of received messages, 8 MiB)
	#   /api/v1/device/messages/ID/parts/N: one received MMS part (default 8 MiB)
	@attachment_upload path /api/v1/attachments
	@device_upload path_regexp ^/api/v1/device/messages(/[^/]+/parts/[0-9]+)?$
	@ordinary_body {
		not path /api/v1/attachments
		not path_regexp ^/api/v1/device/messages(/[^/]+/parts/[0-9]+)?$
	}
	request_body @ordinary_body {
		max_size 1MiB
	}
	request_body @attachment_upload {
		max_size 3MiB
	}
	request_body @device_upload {
		max_size 9MiB
	}

	# Login page only: REPLACE the app's Content-Security-Policy with the same policy plus
	# https://apis.google.com in script-src. Exactly ONE header must reach the browser (browsers
	# enforce all of them together, so a second one can only narrow). A plain
	# `header_down Content-Security-Policy "..."` replaces the app's header. Do NOT also add a
	# deleting line (a header_down whose field name starts with a minus sign) next to it: Caddy
	# runs deletions after settings, so the header would vanish entirely and the page would have
	# no policy at all.
	handle /login {
		reverse_proxy 127.0.0.1:8080 {
			# The policy is ONE long line on purpose: do not wrap it, and copy it exactly.
			header_down Content-Security-Policy "default-src 'self'; script-src 'self' https://apis.google.com; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'"
		}
	}

	# Live updates (Server-Sent Events, GET /api/v1/events): never compress the stream (a
	# compressor holds events back) and pass each event on at once. Dropping Accept-Encoding
	# (request_header runs before encode) keeps `encode` away from it; flush_interval -1
	# flushes after every write.
	@events path /api/v1/events
	request_header @events -Accept-Encoding
	handle @events {
		reverse_proxy 127.0.0.1:8080 {
			flush_interval -1
		}
	}

	# Everything else: plain proxying; the app's own strict policy stays in force.
	# CHANGE the address if the app listens elsewhere (it must listen on 127.0.0.1 only).
	handle {
		reverse_proxy 127.0.0.1:8080
	}

	# Optional HSTS (browsers then refuse plain HTTP for this host for a year; enable only once
	# HTTPS works for good):
	#header Strict-Transport-Security "max-age=31536000"
}
```

### Other proxies and tunnels

Cloudflare Tunnel and similar work too; keep `TRUST_PROXY=false` unless you know exactly which header carries the client IP
and that it is the only path in.

## Firebase (push)

Sending needs FCM: the server cannot make a phone fetch a job otherwise. The signed-in administrator does the whole setup on
one page, **`/admin/fcm`** (*Settings, Push messaging (FCM)*), in three steps. Firebase hands out two JSON files that look alike; each goes
into its own step, and step 3 (*Verify*) checks the result. Extra detail and an error table are at `/admin/firebase-guide`. Google changes console wording over time; the
file field names are stable and the forms validate what you give them.

1. **Step 1: client options (public) from `google-services.json`.** Firebase console, gear icon, Project settings, *General*
   tab, *Your apps* card, select the Android app, press the *google-services.json* button. No Android app listed? Press *Add
   app*, Android, package name `com.a42r.smsgateway`, and skip the remaining wizard screens. On `/admin/fcm` choose the file
   (it is read in your browser; only the four values are used; the upload button, an arrow into a tray, re-reads a pasted file), review the fields and
   press *Save client options*. Done when the page says "Client options saved, project <id>". The values are handed to each
   phone at pairing, so the phone app talks to your project, not anyone else's. Once all four are saved the loader and the
   inputs disappear and the values are shown read-only (they are public identifiers, shown in full) with a
   *Reset client options* button.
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
   and the box becomes a read-only summary with *Re-initialise* (a labelled button) and the red trash-can button *Reset service-account key* (no paste box or upload stays).
   Pasting the wrong file (google-services.json, an
   OAuth client secret) gets a targeted message and nothing is stored.

**Both files are read-only once saved, so they cannot be changed or erased by accident.** To change a value you Reset it and
add the file again. *Reset service-account key* and *Reset client options* are separate red trash-can icon buttons (hover or focus for the name); each opens an in-page
confirmation that states what will be deleted and the consequence (sending returns 503 and phones cannot be woken until you
set it up again), requires ticking *I understand*, then the red *Yes, reset ...* button; *Cancel* and Escape abort. The server
enforces this too: `PUT /api/v1/admin/fcm` answers `409 already_configured` when a stored service account or all four saved
client options would be replaced, and the reset endpoints answer `422 confirmation_required` without `{"confirm":"reset"}`
(see docs/api.md).

The whole setup is done when **Status: Configured: yes** and *Re-initialise* ends with a tick. Pairing a phone to try a real
send comes later, with the Android app. Usually skippable: IAM role for a dedicated service account
(`roles/firebasecloudmessaging.admin`, never Owner/Editor), API-key restrictions/SHA-1, and checking the Firebase Cloud
Messaging API (V1) is enabled (new projects normally have it on); see "Advanced" on those pages.

Never commit either file: `.gitignore` excludes `*google-services*.json`, `*firebase-adminsdk*.json` and `*service-account*.json`.

`FCM_SERVICE_ACCOUNT=/path/to/file.json` is an alternative to storing the key through the page. A configuration that comes from
that file is **read-only in the UI**: the page shows the key as "loaded from the FCM_SERVICE_ACCOUNT file", offers
*Re-initialise* (re-check with Google) but no upload box and no way to delete the file. To change it, edit the file (or unset the
variable) and restart the server. The UI and API refuse to store a key while the file is the source (`409 file_sourced`) and
refuse *Reset* of a file-sourced key, so a stored key can never shadow the file. (If a key was stored first and a file configured
later, the stored key still wins; *Reset service-account key* removes only the stored key, never the file.) A stored key that cannot
be decrypted (master key changed, data damaged) is shown with its error and can be reset from the page. The service-account key is a secret: treat it like the master key.

## Running without Firebase

Everything except waking phones works: the web app, accounts, API tokens, webhook management, stored messages, search.
`POST /api/v1/messages` returns `503 push_unavailable`, probing and resync fail the same way, and pairing QR codes carry no
client options (so a phone cannot register for push). The admin pages show a "push not configured" banner. Configure
Firebase when you want to send.

## Outgoing email (SMTP)

**Required** (the Settings overview shows it red until it is set up): needed to email invitations, verification links and
two-factor recovery. Without it an admin must copy invitation links by hand (a stopgap, still supported) and email recovery is
unavailable. With SMTP configured: signups must verify their address (24 h link), invitations are emailed (7 days),
users can change their email, and a locked-out TOTP user can recover by an emailed link (30 minutes). Without it: signups skip
verification, an administrator copies the invitation link from the *Users* page (`/admin/users`) and sends it by hand, and email recovery is
unavailable.

Configure with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_SECURITY` (`starttls` default, `ssl`,
`none`), or on `/admin/email` (those saved settings override the environment as a whole and the password is stored encrypted).
Send a test mail from that page. Credentials over `SMTP_SECURITY=none` to a non-local host are refused unless
`SMTP_ALLOW_INSECURE_AUTH=true` (do not). Mail goes through an outbox driven by the scheduler, so it can arrive ~15 s late and only
while the server is running.

There is no self-service "forgot password" flow: an administrator resends an invitation for not-yet-accepted accounts, and
for active users the host-side CLI `admin reset-password` is the only reset path today (a signed-in user changes their own
password on *Account security*).

## Pairing a phone

1. Install the Android app. It is distributed as an **APK from the project's GitHub releases**, not through Google Play
   (Play restricts the SMS permission to default SMS apps). Allow installing from your browser/file manager, and disable
   battery optimisation for the app (the Devices page shows a warning when it is not exempt).
2. In the web app open **Devices** and press **Pair a new device** (or open `/devices/pair`). A small QR code, the server
   address and an 8-character one-time code appear, valid 15 minutes. The QR holds only `https://<your host>/pair#code=<CODE>`
   (the code sits in the URL fragment, which browsers never send, so it cannot end up in a server or proxy log); the app fetches
   everything else from `GET /api/v1/device/bootstrap`. A phone camera that opens the link lands on a small `/pair` page that
   says to use the app.
3. In the app scan the QR (or type the server address and the code). The phone registers, receives its credentials and the
   open Devices page shows "Paired successfully: <name>" and the new device at once (live updates), without a reload.
   The app then opens its *Setup checklist*: allow Send SMS, Receive SMS, Phone and SIM information and Notifications, and set Battery
   to Unrestricted (see [android.md](android.md#setup-checklist)).
4. Optionally set a default device and SIM; use the pulse-line *Probe* icon button to test the push path.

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
- Downgrading migrations is not supported; restore a database backup instead.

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
- [ ] Reverse proxy does not log `/invite/`, `/verify-email/`, `/totp/recover/`, `/password-reset/` URLs or request bodies.
- [ ] API tokens: use the narrowest scope (`read` or `send`) and bind to a device where possible; revoke unused ones.
- [ ] The Firebase service-account key is a secret; restrict its IAM role to FCM sending.
- [ ] `.env` is not committed, no secrets in compose files (compose `.env` holds `POSTGRES_PASSWORD`).
- [ ] Container runs a single instance; image is rebuilt periodically for base-image security updates.
- [ ] On a multi-user server, check the Audit log for `device.number_conflict` entries now and then: someone tried to register
      a number or phone that another account holds (see *Phone sign-in*, one account per phone number).
- [ ] Message content is readable by the server (no end-to-end encryption); anyone with the database *and* master key can read it.

## Setup status (Settings overview)

`/admin/settings` shows one card per setup item with a colour AND a symbol AND a word, read from the real server state
(`GET /api/v1/admin/setup-status`): **green border, tick, "Complete"**; **red border, cross, "Needs setup"** for a required item
still to do; **blue border, diamond, "Optional"** for an optional item not set up (an optional item that is set up shows green,
tick, "Complete (optional)"). Push messaging (service-account key AND all four client options) and Email (SMTP) are required;
Authentication (Google sign-in) is optional; local sign-in is always complete. The same small indicator appears on the settings
tabs and on the Users page chips. The audit log is not a setup item.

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

### Phone sign-in (optional)

Users can sign in by approving a request on their registered phone (like an authenticator app with number matching): on the
login page's **Phone** tab they type their email or mobile number, the browser shows a 2-digit number, and the phone's
notification opens a screen with three numbers. Tapping the matching one signs the browser in. The **Password** tab keeps
username/password and the Google button. Administrators always use the Password tab.

- Turn it on under **Settings, Authentication, step 6** (needs push messaging; off by default). The step shows counts only:
  users with an email, with a mobile number on Account security, whose phone reports its SIM number, and with a phone that
  approves sign-ins.
- A phone approves while the app setting *Approve sign-ins on this phone* is on (the default; the app advertises the
  heartbeat capability `phone_auth`). The app can require the fingerprint or screen lock first (*Require fingerprint to
  approve sign-ins*, on by default); an account with two-factor still enters its code when the phone approved without it.
- Users can add a mobile number on **Account security** (password + code to change it; unique per server). The SIM numbers
  the phone reports also work, but many carriers do not tell the phone its number.
- **One account per phone number** (Task 74b). First registration wins: a number a phone of one account reports (or an
  account's mobile field), and the phone itself, cannot be registered on another account until the holder removes that device.
  Pairing and the mobile field are refused with "This phone number is already registered on another account. Contact the
  server administrator."; a heartbeat that reports such a number keeps working but the number is withheld (not stored, so it
  never identifies the second account). Carriers often hide the number, and **nothing verifies the number a phone reports**:
  the uniqueness rule is the control. Every refused attempt goes to the admin **Audit log** (action `device.number_conflict`:
  who tried, which device or account holds it, ids only, never the number) and a `WARNING number conflict: ...` log line; the
  holder sees an alert on the Devices page and their phone gets a notice (at most one per day per other account). To resolve a
  genuine case (a phone handed to another user), ask the holder to remove the device, or remove it yourself (*Users*,
  the user's details, its devices). Data from before this version can still have one number on two accounts; phone sign-in treats that as
  no match until one of the devices is removed.
- Safety rails: requests expire after 2 minutes; one active request per account; 10 rings per hour per account; three
  refusals within an hour pause phone sign-in for that account for an hour (audited, and emailed when SMTP is configured).
  An unknown email or number looks exactly like a known one. No reverse-proxy change is needed (same-origin requests; the
  binding cookie is `__Host-smsgw_plogin`). Data model, API and threat model: `docs/api.md` (*Phone sign-in*) and
  `docs/superpowers/specs/2026-12-25-phone-auth-design.md`.
- The lookup index of phone numbers is an HMAC under a key derived from the master key: a database-only leak does not reveal
  the numbers, a leak of the database **and** the master key does (as for every blind index).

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
5. **Login-page security policy: three alternatives for Google sign-in.** Every page is sent with a strict
   Content-Security-Policy (CSP). Firebase's Google popup flow loads `https://apis.google.com/js/api.js`, which `script-src 'self'`
   blocks, so with Google sign-in switched on and the policy left strict the browser console shows
   *Refused to load the script 'https://apis.google.com/js/api.js'* on **every** load of `/login`, the button does nothing, and
   **local login still works**.
   Note that with Google sign-in enabled **every visit to `/login` contacts Google on page load** (the page initialises the
   Firebase SDK at load so the popup can open from the click, before anyone presses the button); under the strict policy that
   attempt is what logs the console error, once per load, while local login keeps working. Leave Google sign-in off
   (Alternative 1) if you do not want the login page to contact Google at all.
   The app never loosens its own policy; you choose one of three alternatives. (The same text, with your `authDomain` filled in,
   is step 5 on `/admin/auth`, and the troubleshooting rows are on `/admin/firebase-guide#login-security`.)

   **Which alternative should I pick?**

   | Your situation | Pick |
   |---|---|
   | I do not need Google sign-in (or I am not sure yet) | Alternative 1: local sign-in only |
   | I want Google sign-in on a server people really use (production) | Alternative 2: reverse-proxy override for `/login` |
   | I want to try Google sign-in on my own computer before deploying | Alternative 3: localhost proxy |

   The strict policy every page gets (and `/login` when Google sign-in is off):

   ```
   default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'
   ```

   The policy `/login` sends today once Google sign-in is on and the Firebase SDK is vendored (`<authDomain>` is the `authDomain`
   you saved in step 4):

   ```
   default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'
   ```

   **Alternative 1: Local sign-in only.** *Recommended when* you do not need Google sign-in; this is the default, the simplest and
   the safest. Leave *Enable Google sign-in* off. Nothing to change anywhere.

   **Alternative 2: Allow Google on the login page via your reverse proxy.** *Recommended when* this is a production server and
   you want Google sign-in. The app keeps sending its strict policy for `/login`; your proxy **replaces** that header for `/login`
   only with the same policy plus `https://apis.google.com` in `script-src` (nothing else changes):

   ```
   default-src 'self'; script-src 'self' https://apis.google.com; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'
   ```

   Browsers enforce **all** `Content-Security-Policy` headers of a response together (the intersection), so a proxy that merely
   *adds* a second header loosens nothing: the proxy must hide or remove the app's header and send its own. nginx (the excerpt below is the `/login`
   part of the [full nginx example](#full-nginx-example); the page shows the complete configs in tabs; keep your normal
   `location /` for everything else; the four `proxy_*` header/version lines must be the same as in that location, because a
   separate `location` does not inherit them from it):

   ```nginx
   location = /login {
       proxy_pass http://127.0.0.1:8080;
       proxy_http_version 1.1;
       proxy_set_header Host              $host;
       proxy_set_header X-Real-IP         $remote_addr;
       proxy_set_header X-Forwarded-For   $remote_addr;
       proxy_set_header X-Forwarded-Proto $scheme;
       proxy_hide_header Content-Security-Policy;
       add_header Content-Security-Policy "default-src 'self'; script-src 'self' https://apis.google.com; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'" always;
   }
   ```

   (`add_header` inside a `location` replaces any `add_header` lines inherited from the `server` block; repeat the ones you need.)
   Caddy:

   ```caddyfile
   example.org {
       handle /login {
           reverse_proxy 127.0.0.1:8080 {
               header_down Content-Security-Policy "default-src 'self'; script-src 'self' https://apis.google.com; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'"
           }
       }
       handle {
           reverse_proxy 127.0.0.1:8080
       }
   }
   ```

   In Caddy a plain `header_down Content-Security-Policy "..."` replaces the app's header. Do **not** add a deletion line
   (a `header_down` whose field name starts with `-`) in the same block: Caddy applies deletions after settings, so the header
   would disappear entirely and the page would run with no policy. Check (exactly one line each, the first with
   `https://apis.google.com` in `script-src`, the second the strict policy):

   ```sh
   curl -sI https://your-host/login  | grep -i content-security
   curl -sI https://your-host/signup | grep -i content-security
   ```

   *Risks you accept:* scripts from `https://apis.google.com` may run on the login page, in this server's origin, where people
   type their password (third-party code on the credentials page). Allow it for `/login` only: the signed-in pages (messages,
   devices, tokens, admin) never get it, which is what the proxy rule limits. *Revert* by deleting the override from the proxy and
   reloading it; the app's strict policy is back at once, with nothing to change in the app.

   **Alternative 3: Try it on your own machine (localhost).** *Recommended when* you want to test before deploying. With the server
   running at `http://localhost:8080` and step 4 done, run one command in another terminal (Linux; on macOS or Windows use
   `-p 8081:8081` instead of `--network host` and `host.docker.internal:8080` instead of `127.0.0.1:8080`):

   ```sh
   docker run --rm --network host caddy:2-alpine caddy reverse-proxy --from :8081 --to 127.0.0.1:8080 --header-down "Content-Security-Policy: default-src 'self'; script-src 'self' https://apis.google.com; style-src 'self'; img-src 'self' data:; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; frame-ancestors 'none'"
   ```

   Open `http://localhost:8081/login` (not 8080). `localhost` is already in Firebase's *Authorized domains* list, so nothing needs
   adding there. The test proxy applies the policy to every page it serves, which is fine for a test; stop it with Ctrl+C.

   Troubleshooting: two `Content-Security-Policy` lines in `curl -sI` and the same console error (a second header can only narrow:
   replace, do not add); override configured but `/login` still shows the app's policy (the rule does not match `/login`, the proxy
   was not reloaded, or an earlier rule catches the request); the popup opens but login fails with `auth/unauthorized-domain` (the
   host you opened the server from is missing in Firebase's *Authorized domains*: add exactly that host name, no scheme or port).
   Popup opening from the click itself (the config is fetched and the SDK initialised at page load) is what Safari and strict
   popup blockers require. Known limitation: this has been checked in headless Chromium only; try it in Safari and with a strict popup blocker before relying on it.

The SDK bundle is vendored: `server/tools/vendor_firebase.sh` rebuilds it from a pinned `package-lock.json` (`npm ci`), and
`server/tools/vendor_firebase.sh --check` verifies that a rebuild matches the recorded SHA-256. Third-party notices are in
`firebase.LICENSE` and at the end of the bundle.
