# SMS Gateway Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A phone paired to a server can send SMS on an authenticated API call (woken by an encrypted FCM doorbell), upload received SMS, report availability, fire webhooks, and be driven from a basic web app.

**Architecture:** An independent Python server (one process, repository layer over SQLAlchemy Core so SQLite/Postgres/MySQL are interchangeable) owns accounts, devices, jobs, messages and webhooks, and sends FCM data-message doorbells itself using its operator's Firebase project. A Kotlin Android app pairs by QR, receives the doorbell, pulls a signed job, sends the SMS, and uploads inbound SMS. No federation.

**Tech Stack:** Python 3.11+, Flask, waitress, SQLAlchemy Core 2.x, Alembic, `cryptography`, `google-auth`, pytest; Kotlin, Compose, Hilt, Room, WorkManager, Firebase Messaging, minSdk 26; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-24-sms-gateway-design.md` (read §0 amendment first: it voids federation; §14a holds decided details). Reference design (read-only, never copy `fcm-service-account.json`): `/home/philg/src/AndroidStudioProjects/MDRender` — `server/app/{fcm,trigger,crypto,pairing,push_store,retry}.py`, `app/src/main/java/com/a42r/mdrender/cloudpush/`.

**Follow-on plans (not in this plan):** (2) web-app polish + Chrome/Firefox extensions, (3) billing (`PaymentProvider`/PayPal, ledger, 402 enforcement), (4) MMS, (5) Firestore backend, CLI, OpenDoor integration (out of scope for now).

## Global Constraints

- Repo is private; never commit keys, service-account files, keystores. `.gitignore` them in Task 1.
- Server: Python 3.11+, Flask on waitress; storage only through repository interfaces in `smsgw/db/repos.py`; all three DB backends (SQLite default, PostgreSQL, MySQL/MariaDB) run the same tests.
- Doorbell: FCM **data** message, high priority, exactly `{"p": <ciphertext b64>, "i": <iv b64>}`, constant size. AES-256-GCM under per-device `push_key` (32 bytes); IV = `HMAC-SHA256(push_key, push_id)[:12]`; plaintext `{v:1, type: send|sync|ping, server_url, push_id, challenge_key}`.
- Job/sync manifests are RSA-SHA256 PKCS1v15 signed (3072-bit server key), signature in header `X-Manifest-Signature`; server public key is delivered in the pairing QR. App drops anything unsigned or mismatched.
- Pairing token: single-use, 15-minute TTL. Device heartbeat default 3600 s (app setting). Lease default 120 s. Job TTL default 24 h. Doorbell retry: 5 attempts, 30 min apart, only until the phone pulls the job.
- **Sends are at-most-once:** a leased job whose lease expires without a report becomes `unknown`, never resent.
- Job states: `queued, leased, sent, delivered, failed, expired, unknown`. Multipart: `sent` when all segments sent, `delivered` when all delivered, `failed` if any fails.
- Message bodies, sender/recipient numbers, webhook secrets encrypted at rest with server-held keys (envelope). Phone numbers also get a per-account HMAC blind index. Logs mask numbers to the last 3 digits.
- Numbers normalised to E.164; default region from setting `DEFAULT_REGION` (default `AU`).
- Android: package `com.a42r.smsgateway`, minSdk 26, targetSdk 36, Kotlin, Compose, Hilt, Room, WorkManager, JVM 17; version in `version.properties` (semver, never changed on non-main branches); distributed as APK only.
- The service-account private key never leaves the server. The pairing response's optional `fcm` block carries only `projectId, applicationId, apiKey, gcmSenderId`.
- Branching: work on `feature/phase1`; commit per task there; never commit to `main`; no push or MR without explicit instruction. Commit trailer per session attribution.

## Review Focus

- Pairing token used twice or after 15 min → second use/expired returns 410, no device created. (Task 6)
- Phone pulls a job, sends, dies: lease expires → `unknown`, no second doorbell, no resend. (Task 8)
- Recipient in non-E.164 forms (`0412 345 678`, `+61 412345678`, `abc`, empty) → normalised or HTTP 422, never a send to garbage. (Task 8)
- Same inbound SMS uploaded twice (WorkManager retry) → one stored row. (Task 9)
- Webhook URL pointing at `127.0.0.1`/`169.254.169.254` → rejected unless operator allows private targets. (Task 11)
- Device with revoked/invalid FCM token (FCM `UNREGISTERED`) → device `unregistered`, queued jobs fail visibly, not silently. (Task 7)
- SMS body with emoji/multi-segment text, and a 0-length body → segments counted correctly; empty rejected. (Tasks 8, 16)

## File Structure

```
server/
  pyproject.toml, Dockerfile, docker-compose.example.yml
  alembic.ini, smsgw/migrations/
  smsgw/
    app.py              create_app(settings) -> Flask
    config.py           Settings (env -> dataclass)
    scheduler.py        background loop: retries, lease expiry, webhook delivery, probes
    db/engine.py        make_engine(url); db/schema.py tables; db/repos.py Protocols; db/sql_repos.py implementations
    crypto/envelope.py  EnvelopeCrypto; crypto/doorbell.py; crypto/signing.py
    identity.py         LocalIdentity, FirebaseIdentity, sessions
    tokens.py           API tokens + scopes
    pairing.py          QR/code issue + device registration
    deviceauth.py       request authentication for phones
    fcm.py              FcmClient
    doorbell.py         DoorbellService (ring, retry)
    jobs.py             JobService; phone.py numbers; devices.py heartbeat/probe/status
    messages.py         inbound store + resync cursor
    webhooks.py         WebhookService
    api/{v1_client,v1_device,admin}.py   HTTP blueprints
    web/{templates,static}/              basic web app
  tests/
android/                Gradle project (single :app module)
spikes/fcm-secondary/   throwaway
.github/workflows/ci.yml
```

---

### Task 1: Repo scaffold, branch, CI

**Files:** Create `.gitignore`, `server/pyproject.toml`, `server/smsgw/__init__.py`, `server/smsgw/config.py`, `server/tests/test_config.py`, `.github/workflows/ci.yml`, `version.properties` (`MAJOR=0 MINOR=1 PATCH=0 VERSION_CODE=1`).

**Interfaces:** Produces `Settings` (frozen dataclass) and `load_settings(env: Mapping[str,str]) -> Settings` with fields `database_url: str = "sqlite:///data/smsgw.db"`, `identity_provider: Literal["local","firebase"]="local"`, `public_url: str`, `master_key_file: Path`, `server_key_file: Path`, `fcm_service_account: Path | None`, `default_region: str="AU"`, `signup_enabled: bool=False`, `allow_private_webhooks: bool=False`, `heartbeat_default_s: int=3600`, `lease_s: int=120`, `job_ttl_s: int=86400`.

- [ ] Step 1: `git -C /home/philg/src/AndroidStudioProjects/SMSGateway rev-parse --show-toplevel`. If it prints the parent `AndroidStudioProjects`, run `git init` inside `SMSGateway` (the parent repo does not track sibling projects). Create branch `feature/phase1`. Add `.gitignore` covering `*service-account*.json`, `*.keystore`, `keystore.properties`, `google-services.json`, `data/`, `.venv/`, `local.properties`, `build/`.
- [ ] Step 2: Failing test `test_load_settings_defaults` (asserts defaults above with only `PUBLIC_URL` and key-file vars set) and `test_load_settings_rejects_bad_provider` (`IDENTITY_PROVIDER=ldap` raises `ValueError`). Run `cd server && pytest tests/test_config.py` → FAIL.
- [ ] Step 3: Implement `load_settings` in `config.py`; run → PASS.
- [ ] Step 4: `ci.yml`: Python job with matrix `db: [sqlite, postgres, mysql]` using service containers, env `TEST_DATABASE_URL`; a separate Android job running `./gradlew testDebugUnitTest` once `android/` exists (guard with `hashFiles`).
- [ ] Step 5: Commit `chore: scaffold server, CI, settings`.

### Task 2: FCM secondary-project spike (throwaway — gates Tasks 15–16)

**Files:** `spikes/fcm-secondary/` (tiny Android app + `send.py`), nothing from here ships.

**Interfaces:** Produces a written result in `docs/superpowers/spikes/2026-12-fcm-secondary.md`: pass/fail for each of (a)–(d) below, and the exact Firebase API calls that worked.

- [ ] Step 1: Ask the user for two Firebase projects (A: default, B: secondary) each with an Android app registered for the spike's package name, plus service-account JSON for each, stored outside the repo. Do not proceed without them.
- [ ] Step 2: Build the spike app: no `google-services.json`; at runtime `FirebaseApp.initializeApp(context, FirebaseOptions.Builder()…build(), "gw")` from options typed into a text field; show token from `FirebaseMessaging` for that app; a `FirebaseMessagingService` that logs received data messages.
- [ ] Step 3: `send.py <service-account.json> <token> '{"p":"x","i":"y"}'` sends an FCM v1 high-priority data message.
- [ ] Step 4: On the user's S25 verify: (a) init from runtime options, (b) token obtained, (c) data message received with app in background and after 30 min Doze, (d) switch from project A to B via `deleteToken` + re-init and receive only B's messages. Record results.
- [ ] Step 5: If (a)–(d) pass, proceed. If any fail, STOP and report to the user: fallback is "self-hosters build the APK with their own `google-services.json`", which changes Task 15 (no runtime options) and the `/admin/fcm` page in Task 13 (instructions only).
- [ ] Step 6: Commit `docs: fcm secondary-project spike result`.

### Task 3: Database layer

**Files:** Create `smsgw/db/{engine,schema,repos,sql_repos}.py`, `smsgw/migrations/`, `tests/db/conftest.py`, `tests/db/test_repos.py`.

**Interfaces:** Produces `make_engine(url: str) -> Engine`; `run_migrations(url: str) -> None`; Protocols in `repos.py`, each method named operation (no free-form queries): `AccountRepo{create, get, by_username, by_external_id, list_pending, set_status}`, `DeviceRepo{create, get, list_for_account, update_status, set_default_sim, delete}`, `JobRepo{create, get, lease_next(device_id, now, lease_s), set_state, list_expired_leases(now), list_stale_queued(now, ttl)}`, `MessageRepo{insert_if_new(device_id, device_msg_id, …) -> bool, list_conversation, search_recent, max_device_ts(device_id)}`, `WebhookRepo`, `TokenRepo`, `PairingRepo`, `SettingsRepo`; `build_repos(engine) -> Repos` dataclass with one attribute per repo. Entities are frozen dataclasses in `repos.py` (`Account, Device, Sim, Job, Message, Webhook, WebhookDelivery, ApiToken, PairingToken`).

- [ ] Step 1: Parametrised fixture `repos` creating a fresh schema on `TEST_DATABASE_URL` (default SQLite temp file); tests: `test_create_and_get_account`, `test_lease_next_returns_each_job_once` (two sequential `lease_next` calls return the job once then `None`), `test_insert_if_new_dedupes` (second identical insert returns `False`, one row), `test_list_expired_leases`.
- [ ] Step 2: Run → FAIL. Implement schema (SQLAlchemy Core `Table`s, Alembic initial migration generated from it) and `SqlRepos`; `lease_next` must be atomic (`UPDATE … WHERE state='queued' … RETURNING` where supported, else select-for-update inside a transaction).
- [ ] Step 3: Run on SQLite, Postgres, MySQL (`TEST_DATABASE_URL=…`) → PASS on all three.
- [ ] Step 4: Commit `feat(server): repository layer over three databases`.

### Task 4: Crypto primitives

**Files:** Create `smsgw/crypto/{envelope,doorbell,signing}.py`, `tests/crypto/`.

**Interfaces:** Produces
`EnvelopeCrypto(master_key: bytes)`: `encrypt(plain: bytes, aad: bytes) -> bytes`, `decrypt(blob: bytes, aad: bytes) -> bytes`, `blind_index(account_id: str, number: str) -> str`; master key from `master_key_file`, 32 bytes, blob format `v1 || wrapped data key || nonce || ct` (data key per record, wrapped by master; `rotate(old, new)` helper).
`seal_doorbell(push_key: bytes, push_id: str, payload: dict) -> dict` → `{"p","i"}` padded so ciphertext length is constant (pad plaintext to 512 bytes); `open_doorbell(push_key, msg: dict) -> dict`.
`ServerKey.load_or_create(path) -> ServerKey` with `sign(data: bytes) -> str` (b64), `public_pem() -> str`.

- [ ] Step 1: Tests: `test_envelope_roundtrip_and_aad_mismatch_fails`, `test_blind_index_stable_per_account_differs_across_accounts`, `test_doorbell_constant_size` (payloads of different lengths give equal `len(p)`), `test_doorbell_retry_identical` (same push_id → identical output), `test_doorbell_wrong_key_rejected`, `test_signature_verifies_with_public_key`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): envelope, doorbell and signing crypto`.

### Task 5: Accounts, identity, sessions, API tokens

**Files:** Create `smsgw/identity.py`, `smsgw/tokens.py`, `smsgw/api/admin.py`, tests.

**Interfaces:** Consumes Task 3 repos, Task 4 crypto. Produces `IdentityProvider` Protocol `authenticate(credentials: dict) -> Account | None`; `LocalIdentity` (PBKDF2-SHA256 ≥ 600k iterations or argon2; lockout after 5 failures for 15 min); `FirebaseIdentity(project_id)` verifying Google ID tokens via `google-auth`; `signup(username, password) -> Account` (status `pending` unless first user, who becomes admin via `/setup`); `approve(account_id)`; `issue_token(account_id, scopes: set[str], device_id: str | None, label: str) -> str` (returns plaintext once, stores SHA-256); `verify_token(raw) -> ApiToken | None`. Session cookie (HttpOnly, SameSite=Lax, CSRF token on forms). Scopes: `send`, `read`.

- [ ] Step 1: Tests: `test_first_signup_via_setup_is_admin`, `test_pending_account_cannot_login_until_approved`, `test_lockout_after_five_failures`, `test_signup_disabled_returns_403` (`signup_enabled=False`), `test_token_scope_and_device_restriction`, `test_firebase_identity_rejects_wrong_audience` (stub verifier).
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): accounts, identity providers, api tokens`.

### Task 6: Pairing and device registration

**Files:** Create `smsgw/pairing.py`, `smsgw/deviceauth.py`, `smsgw/api/v1_device.py` (register endpoint), tests.

**Interfaces:** Consumes Tasks 3–5. Produces `PairingService.issue(account_id) -> PairingQr{token, code, payload_json}` where payload is `{v:1, server_url, pk: <server public pem>, token, expires, fcm?: {projectId, applicationId, apiKey, gcmSenderId}}` (the `fcm` block present only when the operator has configured client options in settings); `POST /api/v1/device/register {token|code, fcm_token, device_pubkey, signature, name, sims:[{subscription_id, number, label}], model}` → `{device_id, device_auth, push_key_b64}`; the signature is by `device_pubkey` over `fcm_token|token`. `DeviceAuth` authenticates later device calls: `Authorization: Bearer <device_auth>` plus `X-Device-Signature` (device key signs `method|path|sha256(body)|timestamp`, 5-minute skew) → `Device | None`.

- [ ] Step 1: Tests: `test_register_happy_path_creates_device_and_sims`, `test_token_single_use` (second register 410), `test_token_expired_410`, `test_bad_signature_400`, `test_deviceauth_rejects_stale_timestamp_and_bad_signature`, `test_qr_payload_includes_fcm_block_only_when_configured`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): qr pairing and device auth`.

### Task 7: FCM client and doorbell service

**Files:** Create `smsgw/fcm.py`, `smsgw/doorbell.py`, tests.

**Interfaces:** Produces `FcmClient(service_account_info: dict, transport)`: `send(token: str, data: dict[str,str]) -> FcmResult` where `FcmResult.status ∈ {"ok","unregistered","invalid","retry"}`; mints OAuth tokens from the service account (`google-auth`), posts to `https://fcm.googleapis.com/v1/projects/<id>/messages:send` with `android.priority="HIGH"`. `DoorbellService.ring(device: Device, type: Literal["send","sync","ping"], push_id: str) -> FcmResult` (builds payload with `challenge_key`, seals with Task 4, sends; on `unregistered` sets device status `unregistered` and fails its queued jobs with reason). `validate_service_account(path) -> None` (mints a token; raises `ValueError` with a readable message).

- [ ] Step 1: Tests with a fake transport: `test_send_builds_v1_request_high_priority`, `test_unregistered_marks_device_and_fails_queued_jobs`, `test_ring_payload_decrypts_to_expected_fields`, `test_validate_service_account_rejects_garbage`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): fcm client and doorbell service`.

### Task 8: Send jobs: API, lease, report, expiry

**Files:** Create `smsgw/phone.py`, `smsgw/jobs.py`, `smsgw/api/v1_client.py` (send/status), extend `v1_device.py` (pull/report), tests.

**Interfaces:** Consumes Tasks 3–7. Produces `normalise_number(raw: str, region: str) -> str` (E.164, raises `ValueError`); `JobService`: `enqueue(account, to: list[str], text: str, device_id: str | None, sim: str | None, idempotency_key: str | None) -> list[Job]` (device default = account default; sim default = device default; rings `send`); `pull(device) -> SignedManifest | None` (takes lease, returns `{job_id, to, text, sim_subscription_id, lease_expires}` plus `X-Manifest-Signature`); `report(device, job_id, state: "sent"|"delivered"|"failed", segments: {total, sent, delivered, failed}) -> Job`; `expire_sweep(now) -> None` (stale `queued` → `expired`; expired leases → `unknown`). HTTP: `POST /api/v1/messages` (scope `send`; 202 + job ids; 422 bad number/empty text; 409 no usable device), `GET /api/v1/messages/<id>`, `POST /api/v1/device/jobs/pull`, `POST /api/v1/device/jobs/<id>/report`.

- [ ] Step 1: Tests: `test_normalise_number_cases` (`0412 345 678`→`+61412345678`, `+61 412345678`→same, `abc` and `` raise), `test_enqueue_uses_account_and_device_defaults`, `test_idempotency_key_returns_same_job`, `test_pull_takes_lease_once`, `test_lease_expiry_marks_unknown_and_never_rings_again`, `test_multipart_rollup_states`, `test_report_from_other_device_403`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): send jobs with leases and at-most-once semantics`.

### Task 9: Inbound messages and resync

**Files:** Create `smsgw/messages.py`, extend `v1_device.py`/`v1_client.py`, tests.

**Interfaces:** Produces `MessageService.ingest(device, items: list[InboundItem]) -> IngestResult{stored:int, duplicates:int}` where `InboundItem{device_msg_id, direction: "in"|"out", address, body, sim_subscription_id, ts_ms}` (encrypts body/address, blind-indexes address, fires webhook events via Task 11 hook `on_event(event, message)`); `POST /api/v1/device/messages`; `GET /api/v1/messages?conversation=<number>&after=<cursor>&limit=` (scope `read`); `GET /api/v1/search?q=` (scans recent 90 days, decrypt-in-app); `POST /api/v1/devices/<id>/resync` rings type `sync`; `GET /api/v1/device/sync-cursor` → `{max_ts_ms}`.

- [ ] Step 1: Tests: `test_ingest_dedupes_by_device_msg_id`, `test_stored_body_is_ciphertext_in_db` (raw row ≠ plaintext), `test_conversation_lookup_uses_blind_index`, `test_search_window_90_days`, `test_resync_rings_sync_doorbell`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): inbound messages, search, resync`.

### Task 10: Heartbeat, probe, device status

**Files:** Create `smsgw/devices.py`, extend `v1_device.py`, `v1_client.py`, tests.

**Interfaces:** Produces `POST /api/v1/device/heartbeat {battery, network, sims, app_version, unrestricted_battery, interval_s}`; `POST /api/v1/devices/<id>/probe` (rings `ping`; marks `unreachable` if no heartbeat within 60 s via scheduler); `DeviceService.status(device, now) -> "online"|"stale"|"unreachable"|"unregistered"` (`online` = heartbeat within 2×interval); `PATCH /api/v1/devices/<id> {name, default_sim, default}`; `PUT /api/v1/account/default-device`.

- [ ] Step 1: Tests: `test_status_transitions` (injected clock), `test_probe_unanswered_becomes_unreachable`, `test_heartbeat_updates_sims`, `test_default_device_must_belong_to_account`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): heartbeat, probe, device status`.

### Task 11: Webhooks

**Files:** Create `smsgw/webhooks.py`, `smsgw/api/v1_client.py` (CRUD + deliveries), tests.

**Interfaces:** Produces `WebhookService.on_event(event: str, message_or_job) -> None` (enqueues deliveries for matching webhooks: events `message.received|sent|delivered|failed`, `device.offline`; scope device and optional sim number); `deliver_due(now) -> None` called by the scheduler: JSON POST, header `X-Signature: sha256=<hmac of body with the webhook secret>`, retries with backoff `[10s, 1m, 5m, 15m, 30m, 60m]`, 6 attempts, response status/body-prefix logged; body template (`{{from}}`, `{{to}}`, `{{text}}`, `{{device}}`, `{{event}}`) for Slack-style payloads; `validate_target(url, allow_private: bool) -> None` rejects non-http(s), loopback, link-local, RFC1918 and names resolving to them (resolve at create time and again at delivery time); http (non-TLS) allowed only when `allow_private_webhooks`.

- [ ] Step 1: Tests: `test_signature_header_verifies`, `test_retry_schedule_then_gives_up`, `test_template_renders_slack_payload`, `test_validate_target_blocks_loopback_metadata_and_private`, `test_dns_rebinding_blocked_at_delivery`, `test_secret_stored_encrypted`.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: Commit `feat(server): signed webhooks with retry and ssrf guard`.

### Task 12: Scheduler and app assembly

**Files:** Create `smsgw/scheduler.py`, `smsgw/app.py`, `server/tests/test_e2e_flow.py`.

**Interfaces:** `create_app(settings: Settings, *, fcm_transport=None, clock=time.time) -> Flask` wires repos, services, blueprints, `/healthz`, `/setup`; `Scheduler.tick(now)` runs doorbell retries (5 × 30 min until pulled), `expire_sweep`, `deliver_due`, probe timeouts, and `OFFLINE` events; production runs it on a thread every 15 s guarded by a DB advisory lock/row lease so a second process does nothing harmful.

- [ ] Step 1: Failing `test_e2e_flow` with fake FCM and a simulated device client: setup admin → pair → register → `POST /api/v1/messages` → doorbell captured → decrypt → pull → report sent/delivered → webhook fired; and inbound upload → conversation shows it.
- [ ] Step 2: Run → FAIL; implement assembly; run → PASS; run full suite `pytest -q` on SQLite.
- [ ] Step 3: Commit `feat(server): scheduler, app factory, end-to-end test`.

### Task 13: Web app (basic)

**Files:** Create `smsgw/web/` templates + static JS, `smsgw/api/web.py`, tests.

**Interfaces:** Server-rendered pages with vanilla JS: `/login`, `/setup`, `/signup` (when enabled), `/` (conversations + compose with device/SIM picker), `/conversation/<number>`, `/devices` (status, rename, defaults, probe, resync, unpair, pairing QR page `/devices/pair` using a client-side QR library vendored in `static/`), `/webhooks` (CRUD + delivery log), `/tokens`, `/admin/accounts` (approve/reject pending), `/admin/fcm` (self-hosted Firebase setup: paste service-account JSON → `validate_service_account` → store encrypted; fields for the public client options; shows instructions: create Firebase project, register Android app `com.a42r.smsgateway`, leave API key unrestricted or add release SHA-1). Live updates by polling `GET /api/v1/messages?after=` every 5 s. CSRF on all POSTs.

- [ ] Step 1: Tests (Flask test client): `test_pages_require_login`, `test_compose_posts_job_and_shows_pending`, `test_admin_pages_forbidden_for_users`, `test_fcm_setup_rejects_invalid_service_account_and_stores_valid_one_encrypted`, `test_csrf_required`.
- [ ] Step 2: Run → FAIL; implement; run → PASS; manually open in browser and walk the flow once, screenshot into `docs/`.
- [ ] Step 3: Commit `feat(server): basic web app`.

### Task 14: Packaging and self-host docs

**Files:** Create `server/Dockerfile`, `server/docker-compose.example.yml`, `docs/self-hosting.md`, `docs/api.md`.

- [ ] Step 1: Dockerfile `python:3.11-slim`, non-root, volume `/data`; compose example for SQLite and a Postgres variant; env table copied from `Settings`.
- [ ] Step 2: `docker build` and `docker run` with a generated master key; `curl /healthz` returns 200; run migrations on first start.
- [ ] Step 3: Document: first-run `/setup`, `TRUST_PROXY`, backups, key files, Firebase project setup, API reference (all `/api/v1` endpoints from Tasks 5–11).
- [ ] Step 4: Commit `docs/chore: container image, self-hosting and api docs`.

### Task 15: Android scaffold, Firebase bootstrap, pairing

**Files:** Create `android/` Gradle project (`:app`, version catalog, Hilt, Room), `data/PairingStore.kt`, `fcm/FirebaseBootstrap.kt`, `pairing/PairingRepository.kt`, `pairing/PairScreen.kt`, tests under `app/src/test`.

**Interfaces:** Produces `FirebaseBootstrap.ensure(context, fcm: FcmOptions?) : FirebaseApp` (named app `"gw"`; `fcm` null → built-in default options in `BuildConfig`; changing options → `deleteToken`, delete app, re-init — shape proven by Task 2); `PairingPayload.parse(json: String): PairingPayload` (`serverUrl, serverPublicKeyPem, token, expires, fcm: FcmOptions?`); `PairingRepository.pair(payload, codeOrQr): Result<Pairing>` (generates Keystore EC/RSA key `gw-device`, gets FCM token, calls register, stores `deviceId, deviceAuth, pushKey` in encrypted DataStore); single pairing per install (re-pair wipes state + token). QR via Play Services code scanner; manual code entry fallback. Release signing via `keystore.properties` (gitignored).

- [ ] Step 1: Unit tests: `PairingPayloadTest` (valid, expired, missing `pk`, with and without `fcm`), `PairingRepositoryTest` with fake API (`re-pair wipes old state`, `sends signature over fcm_token|token`).
- [ ] Step 2: Run `./gradlew testDebugUnitTest` → FAIL; implement; run → PASS.
- [ ] Step 3: Install on the S25 (`./gradlew installDebug`) and pair against a locally run server through `adb reverse`/LAN; confirm the device appears in the web app. Record in the task commit message.
- [ ] Step 4: Commit `feat(android): scaffold, firebase bootstrap, qr pairing`.

### Task 16: Doorbell, job pull, SMS send

**Files:** Create `fcm/GatewayFcmService.kt`, `crypto/DoorbellCrypto.kt`, `net/GatewayApi.kt` (OkHttp + signing interceptor), `sms/SmsSender.kt`, `sms/SendWorker.kt`, tests.

**Interfaces:** Consumes Task 15 store. Produces `DoorbellCrypto.open(pushKey: ByteArray, p: String, i: String): Doorbell` (same format as server Task 4; fixed test vectors shared with the server test suite in `docs/test-vectors.json`); `GatewayApi.pullJob(): SignedJob?` verifying `X-Manifest-Signature` against the paired server public key (mismatch → discard); `SmsSender.send(job): SendOutcome` using `SmsManager.getSmsManagerForSubscriptionId`, `divideMessage`, per-part sent/delivery `PendingIntent`s; `GatewayApi.report(jobId, state, segments)`. `onMessageReceived` enqueues expedited `SendWorker` (foreground service type `shortService`/`dataSync` as required on API 34+). **At-most-once:** if the process dies after sending starts, nothing resends; the server marks `unknown`.

- [ ] Step 1: Unit tests: `DoorbellCryptoTest` using the shared vectors and wrong-key rejection; `SignedJobVerifyTest` (tampered body rejected); `SmsSenderTest` with a fake `SmsManager` wrapper (3-part message → three sent intents rolled into one `sent` report; emoji text counted in UCS-2 segments; empty body not sent).
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: On the S25: send via `POST /api/v1/messages` with the phone in background and screen off; observe `delivered` in the web app. Repeat with the phone force-stopped mid-send (kill after pull): job ends `unknown`, no second SMS.
- [ ] Step 4: Commit `feat(android): doorbell receive, job pull, sms send`.

### Task 17: Inbound SMS upload and resync

**Files:** Create `sms/SmsReceiver.kt`, `sync/UploadWorker.kt`, `sync/SmsHistoryReader.kt`, `db/Outbox.kt` (Room), tests.

**Interfaces:** `SmsReceiver` (`SMS_RECEIVED`) writes to Room `Outbox(deviceMsgId, direction, address, body, simSubId, tsMs)` then enqueues unique `UploadWorker` (network-constrained, exponential backoff); `deviceMsgId = sha256(address|ts|body|subId)` hex so repeated uploads dedupe server-side; `SmsHistoryReader.since(tsMs): List<InboundItem>` reads `Telephony.Sms`; doorbell type `sync` → fetch `/device/sync-cursor`, upload newer; first pairing offers import (all / last N days / none).

- [ ] Step 1: Unit tests: `deviceMsgId` stability, `Outbox` retains items until ack, `UploadWorker` batches ≤ 100 and deletes only acked ids.
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: S25: receive a text, see it in the web app within seconds; airplane mode, receive, restore → appears once; `resync` pulls history.
- [ ] Step 4: Commit `feat(android): inbound upload, history resync`.

### Task 18: Heartbeat, probe, settings, onboarding

**Files:** Create `heartbeat/HeartbeatWorker.kt`, `ui/SettingsScreen.kt`, `ui/OnboardingScreen.kt`, tests.

**Interfaces:** `HeartbeatWorker` periodic at `heartbeatIntervalSeconds` (default 3600; WorkManager minimum 15 min, so intervals under that use an exact alarm + expedited work; document the limit); doorbell `ping` → immediate heartbeat; payload per Task 10; settings: interval, import-history, default SIM display, server URL (read-only), unpair; onboarding requests `SEND_SMS`, `RECEIVE_SMS`, `READ_SMS`, `READ_PHONE_STATE`, `POST_NOTIFICATIONS`, and battery-optimisation exemption, with a visible "Unrestricted: yes/no" status.

- [ ] Step 1: Tests: `HeartbeatPayloadTest`, `IntervalPolicyTest` (3600→periodic work, 300→alarm path).
- [ ] Step 2: Run → FAIL; implement; run → PASS.
- [ ] Step 3: S25: device shows `online`; switch off network 2× interval → `stale`; probe from web app turns it `online` again.
- [ ] Step 4: Commit `feat(android): heartbeat, probe response, settings, onboarding`.

### Task 19: End-to-end acceptance and release candidate

**Files:** Create `docs/acceptance-phase1.md`; modify `version.properties` only on `main` (not here).

- [ ] Step 1: Against a server in Docker (SQLite) with a self-hosted Firebase project, from outside the phone's network (mobile data on the phone, caller on another network): send a text by API; receive a text; probe; webhook to a real Slack incoming webhook; switch the same server to Postgres by changing `DATABASE_URL` and re-running migrations on a fresh DB.
- [ ] Step 2: Fill the checklist in `docs/acceptance-phase1.md` with observed results. Any failure is reported, not hidden.
- [ ] Step 3: Tag release candidate `v0.1.1-rc.1` (next patch from `version.properties` with `-rc.N`), build signed APK, attach path in the report. Do not push.
- [ ] Step 4: Commit `docs: phase 1 acceptance results`.

### Task 20: Admin CLI, TOTP two-factor, Firebase setup guide (added 2026-12-24 at the user's request; runs after Task 13, before Task 14)

**Files:** Create `server/smsgw/cli.py`, `server/smsgw/totp.py`, `server/smsgw/web/templates/{totp,firebase_guide}.html` (+ static JS), tests `server/tests/test_cli.py`, `server/tests/test_totp.py`, `server/tests/web/test_firebase_guide.py`; modify `smsgw/__main__.py` (subcommands), `identity.py`, `api/admin.py`, `web/`.

**Interfaces:**
- Consumes: `AccountService`/`LocalIdentity` (Task 5), `Services`, `web_bp` and `/admin/fcm` (Task 13), `EnvelopeCrypto`, `SettingsRepo`.
- Produces: `python -m smsgw admin reset-password <username> [--stdin]` (prompts twice with `getpass`; `--stdin` reads one line for scripting; applies the password policy; clears `failed_logins`/`locked_until`; refuses unknown or non-local accounts; exit codes 0/1/2), `python -m smsgw admin list`, `python -m smsgw admin disable-totp <username>`, `python -m smsgw admin create <username>` (creates an active admin only if none exists, else exit 1). The CLI uses the same settings/env as the server and works offline from the running process. `totp.py`: `generate_secret() -> str` (160-bit base32), `provisioning_uri(account, secret, issuer) -> str`, `verify(secret, code, now, window=1, last_step: int | None) -> int | None` (RFC 6238, SHA-1, 6 digits, 30 s; returns the matched step, rejects a step <= last_step: no replay), `new_recovery_codes() -> list[str]` (10 codes, stored as salted hashes, each single-use). Account TOTP state stored encrypted: `totp_secret_enc`, `totp_enabled`, `totp_last_step`, `recovery_hashes` (new Alembic revision, repo methods, tests on all backends).

**Behaviour:**
- First-run `/setup` already makes the first account the admin; it now also offers (not forces) TOTP enrolment right after the password is set, and the CLI `reset-password` is documented there.
- Any **local** account may enrol TOTP from `/account/security` (QR via the vendored/server-side QR from Task 13, plus the text secret and 10 recovery codes shown once; the secret only becomes active after the user confirms one valid code). Login with TOTP enabled needs password then code (or a recovery code) as a second step; the half-logged-in state is a short-lived signed token (5 min) not a session; wrong codes count toward the same lockout as passwords (5 failures/15 min); the existing login rate limit applies. Disable requires a current code and password. Firebase-identity accounts are not offered TOTP (Google handles it). API tokens and device auth are unaffected.
- `/admin/firebase-guide` (admin, linked from `/admin/fcm` and a banner shown to admins on every page while push is not configured): explains that the server runs fine without Firebase (web app, accounts, API all work; **sends return 503 `push_unavailable` and phones cannot be woken** until FCM is configured), then step-by-step setup with these links — (1) create a project: https://console.firebase.google.com/ → Add project; (2) enable the **Firebase Cloud Messaging API (V1)**: https://console.cloud.google.com/apis/library/fcm.googleapis.com (select the project); (3) register an **Android app** with package `com.a42r.smsgateway` (Project settings → General → Your apps); copy the Project ID, App ID (`applicationId`), Web API key (`apiKey`) and Project number (`gcmSenderId`) into the settings form on `/admin/fcm`; (4) create the **service account key**: Project settings → Service accounts → Generate new private key (https://console.firebase.google.com/project/_/settings/serviceaccounts/adminsdk), download the JSON; (5) permissions: the service account needs permission to send FCM messages — the default “firebase-adminsdk” account already has it; for a dedicated account grant IAM role **Firebase Cloud Messaging API Admin** (`roles/firebasecloudmessaging.admin`) at https://console.cloud.google.com/iam-admin/iam, never Owner/Editor; (6) paste/upload the JSON on `/admin/fcm`; the server validates it by minting a token, stores it encrypted, and never shows the private key again; (7) how to keep the API key unrestricted or add the release SHA-1; (8) how to test: pair a phone and use “Probe”. The page notes that the links and role names are from the author's knowledge of Google's consoles at writing time and may have moved; the settings form itself validates the result. Include a “remove Firebase configuration” action (admin, confirm) that deletes the stored service account and client options so the server returns to the no-push state.
- All new pages follow Task 13's CSP/CSRF/no-inline-script rules.

- [ ] Step 1: Failing tests: `test_cli_reset_password_changes_hash_and_clears_lockout`, `test_cli_reset_unknown_or_firebase_account_exit_nonzero`, `test_cli_create_admin_only_when_none_exists`, `test_totp_rfc6238_vectors` (RFC 6238 test vectors for SHA-1), `test_totp_rejects_replay_and_old_step`, `test_totp_window_boundaries`, `test_login_requires_second_step_when_enabled`, `test_recovery_code_single_use`, `test_totp_failures_share_lockout`, `test_enrolment_not_active_until_confirmed`, `test_disable_requires_password_and_code`, `test_secret_encrypted_at_rest`, `test_firebase_guide_page_links_and_admin_only`, `test_banner_shown_while_push_unconfigured_and_hidden_after`, `test_remove_firebase_config_returns_to_not_configured`.
- [ ] Step 2: Run → FAIL; implement; run full suite → PASS (SQLite always; Postgres/MariaDB via `TEST_DATABASE_URL` for the new migration and repo methods).
- [ ] Step 3: Run `python -m smsgw admin reset-password` against a temp database by hand and record the transcript in the report.
- [ ] Step 4: Commit `feat(server): admin cli, totp two-factor, firebase setup guide`.

### Task 21: Account creation paths, email invitations, email-based TOTP recovery (added 2026-12-24 at the user's request; runs after Task 20, before Task 14)

**Files:** Create `server/smsgw/mail.py`, `server/smsgw/invites.py`, `server/smsgw/web/templates/{invite,verify_email,totp_recover,admin_email,admin_users}.html` (+ static JS), new Alembic revision (account `email`, `email_verified`; `account_tokens` table), tests `server/tests/test_invites.py`, `test_mail.py`, `test_totp_recovery.py`; modify `identity.py`, `api/admin.py`, Task 20's TOTP login flow, `config.py`.

**Behaviour (user's rules, verbatim intent):**
- **Anonymous signup** (`Settings.signup_enabled`, from the main web app `/signup`): creates a local account (username, email, password). If SMTP is configured the email must be verified (link, 24 h, single-use) before the account can sign in; if `signup_requires_approval` the account additionally waits for admin approval (existing behaviour).
- **Signup disabled:** an admin creates the account from `/admin/users` (username, email, role) → status `invited`, no password; an **invitation link** `/invite/<token>` (single-use, 7-day TTL, only the SHA-256 stored, token ≥ 32 random bytes) is emailed. The invite page lets the invitee **set a password** (existing policy; optional TOTP offer afterwards) and, when Google sign-in is enabled (`identity_provider == "firebase"` or `firebase_web_config` present), also shows **“Continue with Google”** — Google sign-in matches the invited account by verified email and links `external_id` (never by an unverified email; a mismatching Google email does not link and does not create a second account while signup is off). Admin can resend (invalidates earlier links) or revoke an invitation; the admin sees status invited/active/disabled; the CLI `admin reset-password` remains the lost-admin path. No separate “forgot password” flow is in this task: an admin resending the invitation is the password-reset path for other users (record this limitation in docs).
- **SMTP/email:** `Mailer` Protocol `send(to, subject, text, html=None) -> None` with `SmtpMailer` (STARTTLS or SSL, timeouts 10 s, header-injection-safe: reject CR/LF in any header field) and `FakeMailer` for tests. Configuration: env (`SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_SECURITY=starttls|ssl|none`) and/or the admin page `/admin/email` (stored in SettingsRepo, password envelope-encrypted, never echoed back; “send test email” button; settings page values override env). **When SMTP is not configured** invitations are still created and the admin sees the one-time link on screen to copy (shown once), email verification is skipped (account usable after approval), and email-based TOTP recovery is unavailable (recovery codes only) — the UI states this plainly. Email sending is rate-limited per account and per IP and never reveals whether an address/account exists (generic responses).
- **TOTP opt-in/out and recovery** (builds on Task 20): each local account may opt in. At the second login step a user who lost the authenticator can (a) use a **recovery code**, or (b) request an **email recovery link** sent to the account's verified email (30-minute TTL, single-use, requires the password step already passed in the same half-login state; generic “if the account has a verified email we sent a link” response; rate-limited 3/hour/account). Following the link **disables** TOTP (invalidates the secret and all recovery codes) and signs the user in, then forces the “set up a new authenticator” screen (skippable only after a second explicit confirmation) — i.e. the old TOTP is disabled before a new one is set. A security notification email goes to the user whenever TOTP is enabled, disabled or recovered, and when an invitation is accepted. An account with no verified email can only recover by recovery code or by an admin (`disable-totp` CLI / admin page action, audit-logged).
- **Account email:** required for signup and invitations; changing it requires password (+ TOTP if enabled) and re-verification by link sent to the new address; the old address is notified. The first `/setup` admin may add an email afterwards (not forced).
- All links are built from `Settings.public_url` (never from request `Host`), pages follow Task 13's CSP/CSRF/no-inline-script rules, tokens never appear in logs or in referrers (`Referrer-Policy: no-referrer`; invite/recovery pages exchange the token for a POST-form so the URL isn't reused), all comparisons constant-time on hashes.

- [ ] Step 1: Failing tests: `test_signup_creates_local_account_and_requires_email_verification_when_smtp_configured`, `test_signup_disabled_returns_403`, `test_admin_create_sends_invitation_with_single_use_link`, `test_invite_set_password_activates_account_and_token_dies`, `test_invite_expired_and_resent_link_invalidates_old`, `test_invite_without_smtp_shows_link_once_to_admin`, `test_google_link_by_verified_email_only`, `test_google_with_other_email_does_not_create_account_when_signup_off`, `test_totp_email_recovery_disables_totp_before_new_setup`, `test_email_recovery_requires_password_step_and_verified_email`, `test_email_recovery_generic_response_no_enumeration`, `test_email_recovery_rate_limited`, `test_recovery_link_single_use_and_30min_ttl`, `test_security_notifications_sent`, `test_mailer_rejects_header_injection`, `test_smtp_settings_password_encrypted_and_never_echoed`, `test_links_use_public_url_not_host_header`, `test_email_change_requires_reverification`, `test_no_smtp_means_recovery_codes_only`.
- [ ] Step 2: Run → FAIL; implement; run the full suite → PASS (SQLite always; Postgres/MariaDB via `TEST_DATABASE_URL` for the new revision/repos).
- [ ] Step 3: Manually exercise SMTP against a local dev SMTP sink (e.g. `python -m aiosmtpd -n` or MailHog) and paste the transcript in the report; state plainly that real provider delivery is not tested.
- [ ] Step 4: Commit `feat(server): invitations, email verification, email totp recovery`.

### Task 23: Role separation and admin console (added 2026-12-24 at the user's request; before the Android tasks)

**User's rule (verbatim intent):** the admin login only manages the server — set up cloud messaging (FCM) and Firebase authentication, list local and cloud users and their devices, and remove/block users and devices. A **user** login is required to register devices, set up API keys for third parties (no OpenDoor-specific work), and webhooks against a device. The admin does none of the user things.

**Interpretation / my calls (the user can overrule):**
- Roles stay `admin` and `user`, but they are now **disjoint in what they may do**: an `admin` session/token gets 403 `admin_cannot_use_user_features` on every user feature (device pairing and registration, own devices/SIMs views, send, conversations/messages/search, webhooks, API tokens). A `user` gets 403 on every `/admin` page and `/api/v1/admin/*` route. Someone who wants both needs two accounts. Admins keep: login/logout, their own password and TOTP (`/account/security`), and the admin console.
- **Privacy:** admins never see message content, SIM phone numbers, webhook URLs/secrets or API-token values; they see metadata only (names, status, counts, last-seen, versions).
- "Cloud user" = an account whose identity comes from Firebase Google sign-in (`external_id` set, no password); "local user" = username/password account. Block = status `disabled` (reversible; all sessions, tokens, devices and webhooks of that user stop immediately — existing behaviour); remove = hard delete with cascade after a typed confirmation.
- Admin-created invitations (signup-disabled mode) stay part of the admin console.

**Files:** modify `smsgw/api/admin.py`, `v1_client.py`, `v1_device.py`, `v1_account.py`, `v1_lifecycle.py`, `web.py`, `identity.py`, `deviceauth.py`, templates/static under `smsgw/web`, `config.py`; create `smsgw/audit.py`, `smsgw/api/v1_admin.py`, `smsgw/web/templates/{admin_home,admin_users,admin_user_detail,admin_auth,admin_audit,admin_settings}.html` (+ static JS), migration 0006 (audit_log; device status `blocked`), `server/smsgw/web/static/vendor/firebase/` (see below), tests under `server/tests/admin/`.

**Behaviour:**
1. **Role enforcement matrix** — one decorator/guard `require_user_feature` / `require_admin` applied at the blueprint level so new routes can't forget it; a test enumerates `app.url_map` and fails when a route under `/api/v1` is neither public, nor admin-only, nor user-only, nor shared (login/logout/csrf/account-security) — an explicit allow-list in code. Pages: admin lands on `/admin`; `/`, `/devices`, `/webhooks`, `/tokens`, `/conversation/*` redirect an admin to `/admin`; nav is role-specific.
2. **Admin console** `/admin` (dashboard): counts (users local/cloud/pending/blocked, devices online/stale/unreachable/blocked, queued jobs), and status of FCM / Firebase authentication / SMTP (configured yes/no — no secrets) with links to the setup pages.
3. **Users** `/admin/users` + `GET /api/v1/admin/users?type=local|cloud&status=&q=&page=`: list local and cloud users together with type, username/email, status, role, TOTP on/off, created, device count, last seen; detail page `/admin/users/<id>` lists the user's devices (name, model if stored, status, last heartbeat, app version, battery, number of SIMs — no numbers) with per-device actions. Actions (admin, CSRF, session-only, audit-logged): block/unblock user (`POST .../block`, `.../unblock`), delete user (`DELETE`, body `{confirm: "<username>"}`; cascades devices/messages/jobs/webhooks/tokens), block/unblock device (new reversible device status `blocked`: DeviceAuth 401, queued jobs failed `device_blocked`, doorbell/probe skipped; unblock restores access but not failed jobs), remove device (revoke + delete row with cascade; confirm). An admin cannot block, delete or demote themselves or the last admin; admins are listed (read-only actions on other admins: block/delete allowed except last admin). Existing invitation actions move under this page.
4. **Server settings** (`/admin/settings` hub with sub-pages; changes apply without restart, stored in `SettingsRepo`, env remains the default): (a) **Messaging** = existing `/admin/fcm` + guide; (b) **Authentication** `/admin/auth` + `GET/PUT /api/v1/admin/auth`: Firebase authentication on/off, `project_id`, web config (`apiKey`, `authDomain`, `appId`, `projectId`, optional `messagingSenderId`), shown fields validated (project id matches), “Local username/password sign-in” always on (cannot be turned off from the UI — lockout protection), signup policy (`signup_enabled`, `signup_requires_approval`) editable here; `FirebaseIdentity` reads the project id/audience at request time from these settings (fallback to env `FIREBASE_PROJECT_ID`/`IDENTITY_PROVIDER`); (c) **Email** = existing `/admin/email`; each sub-page shows current state and the doc link.
5. **Google (Firebase) sign-in on `/login`** when Authentication is enabled and configured: vendor the Firebase JS Auth SDK as a single self-contained file under `static/vendor/firebase/` (modular build bundled with esbuild or equivalent via a reproducible script `tools/vendor_firebase.sh` that pins the version, records the SHA-256 and copies the Apache-2.0 LICENSE; if the network or npm is unavailable, implement everything else, ship the script, show an admin warning “Firebase JS SDK not vendored — run tools/vendor_firebase.sh”, and say so in the report — do not fake a bundle). `login.js` (no inline script) fetches the web config from `GET /api/v1/auth/firebase-config` (public, contains only the public web config), runs Google popup sign-in, posts the ID token to `POST /api/v1/auth/login/firebase` (existing server-side verification with audience = project id; unknown user follows signup rules; blocked/pending users get the existing generic errors). **CSP:** keep the strict CSP everywhere; on `/login` only, and only when Firebase auth is enabled, extend narrowly: `connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com; frame-src https://<authDomain> https://accounts.google.com; script-src 'self'` and nothing else (test both states). State plainly that this flow can only be verified by a human in a browser; add steps to `docs/acceptance-phase1.md`.
6. **Audit log:** table `audit_log(id, ts, actor_id, action, target_type, target_id, detail)` (no secrets, no content); written for every admin mutation (block/unblock/delete user/device, settings changes, FCM/auth config changes — values never logged); `/admin/audit` shows the latest 200 with filters.
7. **Docs:** update `docs/self-hosting.md`, `docs/api.md` (the api-docs test must still pass), README and the in-app Firebase guide for the role split, the Authentication page, and that an admin needs a separate user account to register phones.

- [ ] Step 1: Write failing tests first (observe RED): `test_admin_forbidden_on_every_user_route`, `test_user_forbidden_on_every_admin_route`, `test_route_classification_is_exhaustive`, `test_admin_never_sees_message_content_or_sim_numbers_or_secrets`, `test_users_list_filters_local_and_cloud`, `test_block_user_stops_sessions_tokens_devices_webhooks`, `test_delete_user_requires_typed_confirmation_and_cascades`, `test_cannot_block_or_delete_self_or_last_admin`, `test_block_device_rejects_deviceauth_and_unblock_restores`, `test_remove_device_cascades`, `test_audit_log_written_for_each_admin_mutation_without_secrets`, `test_auth_settings_apply_without_restart`, `test_local_login_cannot_be_disabled`, `test_firebase_config_endpoint_public_fields_only`, `test_csp_strict_everywhere_except_login_when_firebase_enabled`, node tests for any new JS.
- [ ] Step 2: Implement; run the full suite (SQLite) plus `tests/db` on Postgres 16 and MariaDB 11 for migration 0006; node tests.
- [ ] Step 3: Do NOT touch the already running dev server (port 8080, `server/data-dev/`) — use temp dirs/ports for any manual run.
- [ ] Step 4: Commit in 2–3 green commits (role enforcement+audit / admin users+devices console / auth settings + Google sign-in).
