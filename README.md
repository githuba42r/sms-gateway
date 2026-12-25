# SMS Gateway

Turn an Android phone into an SMS gateway you can drive from anywhere: post a message to your server, the server wakes the phone
with a Firebase Cloud Messaging push, the phone fetches the job and sends the SMS; texts the phone receives are uploaded to the
server where you can read, search, and forward them to webhooks. No VPN needed.

**Licence: TBD. This repository is private; no licence has been chosen and none is granted.**

## Architecture

```
  your app / script / browser                                  Google FCM
        |  HTTPS (session cookie or API token)                  (encrypted "doorbell" only)
        v                                                            |
  +-----------------------------------------+   wake-up push        v
  |  smsgw server  (Flask + waitress)       | ---------------->  +---------+
  |  accounts, jobs, messages, webhooks,    |                    | Android |  sends / receives SMS
  |  scheduler, web UI, SQL database        | <----------------- |  app    |
  +-----------------------------------------+  signed requests   +---------+
        |  HTTPS POST, HMAC-signed                       pull job, report state,
        v                                                upload received SMS, heartbeat
   your webhook receivers
```

Every server is independent: it holds its own Firebase project credentials and talks to FCM itself. There is no master server or
relay (the design's federation idea was dropped; see the amendment at the top of the spec).

## Components

| Path | What |
|---|---|
| `server/` | Python >=3.11.10 server (`smsgw` package): REST API, web app, scheduler, SQLite/PostgreSQL/MySQL storage, admin CLI, Docker image |
| `docs/self-hosting.md` | Run, proxy, back up, upgrade and secure a server |
| `docs/api.md` | HTTP API, device signing, doorbell and webhook formats (kept in sync by a test) |
| `docs/acceptance-phase1.md` | Manual acceptance checks for the web UI and the phone |
| `docs/superpowers/` | Design spec and implementation plan |
| `android/` | Android app (Kotlin): pairing, SMS and MMS send/receive, contacts sync, see `docs/android.md` |
| `extension/` | Browser extension (Manifest V3) for Chrome and Firefox: send an SMS and browse conversations from the toolbar; `./build.sh chrome\|firefox` |
| `website/` | Static project website (home, privacy policy, terms) |
| `docs/android.md`, `docs/contacts.md`, `docs/device-removal.md` | Android app behaviour, contacts sync, removing a device |

## Status (phase 1)

- Server and web app: pairing, send, receive, delivery reports, multi-device and multi-SIM, heartbeat and probe, Conversations and
  Contacts pages, signed webhooks with an SSRF guard, scoped API tokens, local and Google sign-in, TOTP, invitations and email, admin
  tools, Docker image.
- Android app: pairs with a server, sends and receives SMS, uploads message history on request, and syncs contacts.
- Contacts: two-way sync. Contacts you add, edit or delete in the web app are applied to the phone's address book when the optional
  Edit contacts permission is granted (see `docs/contacts.md`).
- Sign-in: password, optional TOTP, Google, and optional phone-approved sign-in (number matching on the registered phone, fingerprint
  or screen lock first by default) for the web app and the browser extension; see `docs/api.md` (Phone sign-in), `docs/android.md` and
  `docs/self-hosting.md`.
- MMS: receive and send are implemented and are **Beta** (sending is off by default); see `docs/api.md` and `docs/android.md`.
- Browser extension: Manifest V3 for Chrome and Firefox. It stores the server URL and an API token in the browser's extension storage
  (plain text) and asks permission only for your server's origin. See `extension/README.md`.
- Roles are separate: an **admin** account manages the server only (users and their devices as metadata, block/remove, FCM,
  Firebase authentication, email, audit log); a **user** account registers phones, creates API keys and webhooks and sends
  messages. An admin who wants to register a phone needs a second, normal user account. Until `/setup` has created the first
  administrator the server offers nothing but `/setup`.
- Billing and payment providers from the original design are not part of phase 1.

## Quick start

```bash
cd server
cp .env.example .env     # set PUBLIC_URL
docker compose -f docker-compose.example.yml up -d --build
```

Then open `PUBLIC_URL/setup`. Full instructions: [docs/self-hosting.md](docs/self-hosting.md). API: [docs/api.md](docs/api.md).

## Development

```bash
cd server
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                          # SQLite
TEST_DATABASE_URL=postgresql+psycopg://postgres:test@localhost:5432/smsgw .venv/bin/pytest   # other databases
```

Design spec: [docs/superpowers/specs/2026-12-24-sms-gateway-design.md](docs/superpowers/specs/2026-12-24-sms-gateway-design.md).
