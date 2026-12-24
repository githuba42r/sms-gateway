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
| `android/` | Android app (not yet in the repository) |

## Status (phase 1)

- Server: feature complete for phase 1: pairing, send, receive, delivery reports, multi-device and multi-SIM, heartbeat and probe,
  signed webhooks with an SSRF guard, API tokens, local and Google sign-in, TOTP, invitations and email, admin tools, Docker image.
- Roles are separate: an **admin** account manages the server only (users and their devices as metadata, block/remove, FCM,
  Firebase authentication, email, audit log); a **user** account registers phones, creates API keys and webhooks and sends
  messages. An admin who wants to register a phone needs a second, normal user account. Until `/setup` has created the first
  administrator the server offers nothing but `/setup`.
- Android app and browser extensions: not built yet; the device protocol they implement is specified in `docs/api.md`.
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
