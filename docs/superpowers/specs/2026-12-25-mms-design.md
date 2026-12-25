# MMS (receive and send) — Design

Status: draft for review. Date: 2026-12-25. Branch: `feature/phase1`.
Amends `2026-12-24-sms-gateway-design.md` §3 ("No MMS") and §12 (MMS was phase 4): **MMS receive and send move into the MVP**,
on the user's request: *"mvp should also include receiving mms and sending mms -- drag and drop into the webapp to start sending a
mms to a contact"*.

Fixed context (decided by the user, not reopened here):
- The app is **not** the default SMS app in the MVP. The phone's own messaging app (Samsung Messages or Google Messages on the
  Samsung S25, Android 15) stays default and downloads MMS itself. Becoming the default SMS app (with phone-side delete sync) is
  **stage 2, after the MVP**. Everything below must work without it; §9 lists what stage 2 improves.
- Everything is encrypted like the rest: attachments are envelope-encrypted at rest, sizes are capped, the server stores
  ciphertext blobs, the web app shows decrypted content only to the logged-in owner. Administrators never see content.
- §14a "Crash mid-send: never retry" applies to MMS unchanged.

---

## 1. Decisions in one table

| # | Question | Decision |
|---|---|---|
| D1 | Can a non-default app receive MMS? | **Yes, read-only, after the default app has downloaded it**: read `content://mms` + `/addr` + `/part` with `READ_SMS`. Not by downloading it ourselves. |
| D2 | Trigger for receive | `WAP_PUSH_RECEIVED` (optional `RECEIVE_MMS`) as an early wake-up, plus a `ContentObserver` on `content://mms-sms/` while the process lives, plus the existing history/sync sweep as the safety net. |
| D3 | Can a non-default app send MMS? | **Yes**: `SmsManager.sendMultimediaMessage` needs only `SEND_SMS`; the platform's MMS service does APN/MMSC work and writes the Sent copy to the provider for a non-default caller. |
| D4 | PDU encoder | **Own minimal Kotlin `m-send-req` encoder** (+ tiny `m-send-conf` parser), verified in JVM tests against golden vectors and against AOSP's Apache-2.0 `mmslib` parser used *test-only*. No GPL code. |
| D5 | MMS send in the MVP | Ships, but **labelled "Beta" and off per device until enabled**, until the S25 spike (task M0) and two weeks of use pass. Receive ships as a normal feature. |
| D6 | Upload model (web) | **Two-step**: `POST /api/v1/attachments` (raw body) then `POST /api/v1/messages` with `attachments: [ids]`. No multipart. |
| D7 | Blob storage | Behind a `BlobStore` interface; default implementation is a separate DB table `attachment_blobs` (works on SQLite/PG/MySQL and keeps multi-replica possible). Filesystem store is a later option. |
| D8 | Who resizes images | **The browser** (canvas re-encode, which also strips EXIF/GPS) to fit the SIM's carrier limit. The server never decodes media. The phone fails cleanly (`mms_too_large`) if the PDU is still too big. |
| D9 | Thumbnails | Made by whoever has the pixels: the browser for outbound, the phone for inbound. The server only stores them as small extra attachments. |
| D10 | Delivery state | MMS jobs end at `sent` (MMSC accepted). No `delivered` in the MVP. |
| D11 | Group MMS | Received group MMS are stored and shown (participants listed). Sending is one-to-one per recipient (like SMS today); group send / reply-all is deferred. |
| D12 | Old apps | Server leases an MMS job only to a device that advertises `caps: ["mms_send"]`; an old app can never receive an MMS manifest and send just its text. |
| D13 | Ship send in the MVP? (§10 Q1, user ruling) | **Yes, as "Beta", off by default per phone**: the app advertises `mms_send` only while its "MMS sending (Beta)" toggle is on; the server gates on that capability (`409 device_lacks_mms`, D12). |
| D14 | Quota and part cap (§10 Q4) | **1 GiB per account, 8 MiB per received part** (the §3.2 defaults). No separate attachment retention: attachments follow the text (deleted with the message, tombstoned with it, removed with the device and the account). |
| D15 | History/resync (§10 Q5) | History import and Resync **include MMS parts**; the phone uploads history parts on **Wi-Fi only by default** (live inbound parts on any network). |
| D16 | "Send original" (§10 Q6) | **Never**: sent photos are always re-encoded in the browser (shrunk to the carrier limit, EXIF/GPS stripped). |
| D17 | Group MMS (§10 Q7) | Shown **in the sender's thread with a participants line**; sending stays one-to-one per recipient. |
| D18 | MMS delivery reports (§10 Q8) | **Stop at `sent`** in the MVP (D10); no `m-delivery-ind` parsing. |
| D19 | Migration number | The data model below ships as migration **`0015_mms_attachments`** (0012-0014 are taken by conversation read/star, history sync and contacts work in parallel); the controller re-chains `down_revision` when merging. |

---

## 2. Android platform evidence

Sources are listed in §11; citations are `[S#]`.

### 2.1 Receiving

**Broadcasts.** `WAP_PUSH_DELIVER_ACTION` "will only be delivered to the default sms app. That app is responsible for writing the
message and notifying the user." `WAP_PUSH_RECEIVED_ACTION` "will be delivered to all registered receivers as a notification. These
apps are not expected to write the message or notify the user." Both "Require RECEIVE_MMS or RECEIVE_WAP_PUSH (depending on WAP PUSH
type)" [S1]. `WAP_PUSH_RECEIVED_ACTION` is on the implicit-broadcast exception list, so a manifest receiver still works on targetSdk 26+
[S2].

**What the push carries.** Only the WAP push itself: `transactionId`, `pduType`, `header`, `data` [S1]. For MMS `data` is an
`m-notification-ind` (message type 0x82): sender, size, expiry and the **content location URL** on the carrier's MMSC. The picture,
text and recipients are **not** in it. The content has to be fetched over the MMS APN, which the default app does
(`SmsManager.downloadMultimediaMessage`).

**Could we download it ourselves?** Technically `downloadMultimediaMessage` is public and the system broker checks `RECEIVE_MMS`
("Download MMS message") rather than the default role [S3], [S4]. We do **not** do it: it doubles the carrier fetch, some MMSCs serve
a message once or treat the retrieval acknowledgement as final (the default app could then fail), it costs mobile data, and the
provider row (the user's copy) would still be written only by the default app. Rejected.

**The reliable route (D1).** After the default app has downloaded the message, the platform/default app writes it to the telephony
provider, which any app with `READ_SMS` can read:

| Provider | What we read | Notes |
|---|---|---|
| `content://mms` | `_id`, `thread_id`, `date` (**seconds**), `date_sent`, `msg_box` (1 inbox, 2 sent, 4 outbox, 5 failed), `m_type` (132 = retrieve-conf, i.e. downloaded inbound; 128 = send-req, i.e. sent; 130 = notification-ind, i.e. **not downloaded yet**), `m_id` (MMS Message-ID), `sub` + `sub_cs` (subject), `sub_id` (subscription), `tr_id`, `ct_t` | Skip `m_type=130` until it becomes 132 (auto-download off, roaming, no data). |
| `content://mms/{id}/addr` | `address`, `type` (137 FROM, 151 TO, 130 CC, 129 BCC), `charset` | Gives the sender and **every** group participant (our own number appears as TO; dropped by matching the SIM numbers). |
| `content://mms/part` (`mid = id`) | `_id`, `seq`, `ct` (content type), `name`, `fn`, `cl` (content location), `cid`, `chset`, `text` (for `text/plain` parts), `_data` (internal path, not used) | Binary parts are opened with `ContentResolver.openInputStream(content://mms/part/{_id})`. `application/smil` is layout only and is ignored. |

Readable with `READ_SMS`: text parts, image/video/audio/vCard/any other parts as bytes, subject, sender, all participants, sub id,
time, Message-ID. Sizes are whatever the carrier delivered (bounded by the carrier MMS limit, typically hundreds of KB to a few MB).

**Timing.** A push arrives in seconds; the default app downloads within seconds to minutes (longer on a weak network or when it waits
for data). So the receive pipeline is "wake on push, then poll the provider at +20 s, +60 s, +3 min, +10 min, +30 min", plus the
`ContentObserver` (instant while our process is alive) and the existing sync sweep. Inbound MMS will typically reach the server
15-90 s after the phone shows it, which is acceptable.

**Dedupe key.** `device_msg_id = SHA-256 hex of "mms-v1|" + direction + "|" + m_id` when `m_id` is present (stable across provider
re-numbering, backup/restore and re-reads); else `"mms-v1p|" + direction + "|" + _id + "|" + date`. The `mms-` prefix keeps it from
ever colliding with the SMS key space (`InboundOutbox`). Vectors go in `docs/test-vectors-mms.json`.

**RCS.** RCS chats are not MMS. What lands in the provider depends on the default app and version: SyncTech (SMS Backup & Restore)
reports that unencrypted RCS rows are readable via `READ_SMS`, that **end-to-end encrypted RCS rows are "Restricted" and readable only
by the default SMS app** (formalised in Android 17, with an adb-only `READ_RESTRICTED_MESSAGES`), and that a Google Messages build
stopped writing *outgoing* RCS to the database [S7], [S8]. The S25 is on Android 15 today; an upgrade can hide RCS from us. Decision:
we upload what the provider gives us under `READ_SMS`; RCS is not a supported channel and is stated so in the docs.

**Not possible without the default role (stated in `docs/android.md`):**
- receiving `WAP_PUSH_DELIVER` / being the app that downloads, acknowledges and stores MMS;
- writing, deleting or marking read in the provider (the user's phone copy is never changed by the gateway);
- seeing an MMS the default app has not downloaded (auto-download off, roaming, data off): only the notification exists;
- MMS delivery/read reports as the default app sees them (we can at most observe `m-delivery-ind` pushes, see D10);
- reading end-to-end-encrypted RCS (even the default role helps only for RCS rows; RCS itself has no public send API).

### 2.2 Sending

**API.** `SmsManager.sendMultimediaMessage(context, contentUri, locationUrl=null, configOverrides, sentIntent)`; requires
`FEATURE_TELEPHONY_MESSAGING` [S3]. The system broker enforces `SEND_SMS` + the `OP_SEND_SMS` app-op, not the default role [S4].
Use the per-subscription manager (`getSystemService(SmsManager).createForSubscriptionId(subId)`); `getDefault()` on a multi-SIM phone
can fail with `RESULT_NO_DEFAULT_SMS_APP` [S3]. This is how dual-SIM selection works, identical to SMS today.

**PDU.** The caller hands over a complete, encoded `m-send-req` (OMA MMS 1.2 binary encapsulation). The platform does not build it.
`SendRequest` reads at most `MMS_CONFIG_MAX_MESSAGE_SIZE` bytes from the Uri [S5], so an oversize PDU fails.

**Encoder choice (D4).** Options:
| Option | Licence | Verdict |
|---|---|---|
| AOSP hidden `com.google.android.mms.pdu.PduComposer` | not public API (hidden, may be blocked) | no |
| AOSP Messaging app `mmslib` (`com.android.messaging.mmslib.pdu`) | Apache-2.0 | large (~10k lines incl. persister/cache); **used test-only** to parse our output |
| klinker41 `android-smsmms` | Apache-2.0 [S6] | old, drags APN/legacy sending code; no |
| QKSMS, Signal forks | GPL/AGPL | no (licence deferred, keep options open) |
| **Own encoder** | ours | **yes**: we need only `m-send-req` with `multipart/related` + SMIL + text + N media parts (~400-600 lines), and `m-send-conf` parsing (Response-Status, Message-ID). Fully JVM-testable. |

Header set: `X-Mms-Message-Type=m-send-req`, `X-Mms-Transaction-Id` (random), `X-Mms-MMS-Version=1.2`, `From=insert-address-token`,
`To=<E.164>/TYPE=PLMN`, optional `Subject` (UTF-8), `X-Mms-Message-Class=personal`, `X-Mms-Delivery-Report=No`,
`X-Mms-Read-Report=No`, `Content-Type=application/vnd.wap.multipart.related; start=<smil>; type=application/smil`. Parts: SMIL first,
then `text/plain; charset=utf-8`, then media with `Content-ID` and `Content-Location` (sanitised ASCII names).

**Content Uri.** Write the PDU to `noBackupFilesDir/mms-out/<job_id>.pdu` and expose it through an `androidx.core.content.FileProvider`
(`exported=false`, `grantUriPermissions=true`, a path config that exposes only `mms-out/`). The broker grants the phone process read
access to the Uri for the call [S4]; no `FLAG_GRANT_*` dance on our side beyond the provider declaration. Delete the file when the
result arrives or the job is abandoned.

**Size limit.** `SmsManager.getCarrierConfigValues()` → `MMS_CONFIG_MAX_MESSAGE_SIZE` ("maxMessageSize", bytes) [S3] (or
`CarrierConfigManager.KEY_MMS_MAX_MESSAGE_SIZE_INT`), per subscription. AOSP's built-in fallback is small (300 KiB); carriers
commonly set ~300 KiB to ~1 MiB, some more. The phone reports the value per SIM in its heartbeat; the web app sizes against it (§5).
`configOverrides` is passed as `null` (we never raise the carrier limit).

**Carrier APN/MMSC.** Handled entirely by the platform MMS service using the carrier's MMS APN. Our app needs no network permission
beyond what it has. Failure modes are reported as codes: `MMS_ERROR_INVALID_APN`, `UNABLE_CONNECT_MMS`, `HTTP_FAILURE`
(+`EXTRA_MMS_HTTP_STATUS`), `IO_ERROR`, `RETRY`, `CONFIGURATION_ERROR`, `NO_DATA_NETWORK`, `INVALID_SUBSCRIPTION_ID`,
`INACTIVE_SUBSCRIPTION`, `DATA_DISABLED` (API 33+), `MMS_DISABLED_BY_CARRIER` (API 35+) [S3]. MMS normally needs **mobile data**
(the MMS APN), even on Wi-Fi; with mobile data off it fails (`DATA_DISABLED`/`NO_DATA_NETWORK`) unless the carrier/OEM allows MMS with
data off. These map 1:1 to `failure_reason = mms_error_<name>` and a plain-language hint in the web UI.

**Result callbacks (D10).** `sentIntent` fires once: `RESULT_OK` means the MMSC answered with `m-send-conf`, delivered as bytes in
`EXTRA_MMS_DATA` [S3]; `SendRequest` marks the message failed unless `sendConf.getResponseStatus() == RESPONSE_STATUS_OK` [S5]. We
parse the send-conf ourselves: Response-Status OK + Message-ID → job `sent` with `mms_message_id`; not OK → `failed`
(`mms_rejected_<status>`). There is **no delivery callback**: delivery to the handset would come as an `m-delivery-ind` WAP push
(only if requested in the send-req), which we do not request in the MVP. The `sentIntent` must be an **explicit, `FLAG_MUTABLE`**
PendingIntent, because the platform fills in extras (Android 12+ needs explicit mutability; Android 14 forbids mutable *implicit*
ones; ours is explicit to `SmsResultReceiver`).

**Does the sent MMS appear in the phone's messages app?** In AOSP, yes: `SendRequest.persistIfRequired` writes to
`Telephony.Mms.Sent` when `SmsApplication.shouldWriteMessageForPackageAsUser(creator)` is true [S5], and that returns
`!isDefaultSmsApplication(...)`, i.e. **true for a non-default caller** [S9]. So the platform writes the Sent copy *because* we are not
default. Whether Samsung's build keeps this and whether Samsung Messages / Google Messages show it in the thread must be checked on the
S25 (task M0). Consequence for us: the history uploader will see our own sent MMS in `content://mms` (`msg_box=2`). It is matched to
its job by Message-ID (exact, see §3.5), not by the 10-minute heuristic used for SMS.

**RCS on Samsung.** `sendMultimediaMessage` always goes as carrier MMS, never RCS. If the user's default app has an RCS chat with
that contact, our message still arrives as MMS (the recipient's app may show it in the same thread or a separate "MMS" bubble). If
the platform does not persist our Sent copy, the user's phone will not show it at all; the web app is then the only record. Stated in
the docs.

**Android 15 specifics.** (a) Sideloaded apps hit "restricted settings" before SMS-group permissions, `RECEIVE_MMS` included; the
existing guidance covers it. (b) `dataSync` foreground services have a 6 h per 24 h budget on Android 15: MMS sends and part uploads
are short, expedited work stays well inside it. (c) Nothing in Android 15 blocks `sendMultimediaMessage` for a non-default holder of
`SEND_SMS` that we know of; M0 confirms it on the S25.

**Verdict on reliability (D5).** The API is public, documented and used by non-default apps; the platform does the hard parts. The
risk is concentrated in carrier/OEM behaviour we cannot test from a JVM: PDU acceptance by the MMSC, the carrier size limit, data-off
behaviour, Samsung persisting the Sent copy. That is "reliable enough to ship" only after it works on the user's S25 and carrier.
Hence: **MVP includes MMS send as "Beta"** (per-device toggle, default off, clear failure reasons), receive as standard.

---

## 3. Server and API

### 3.1 Data model (migration `0015_mms_attachments` (D19), SQLite/PG/MySQL)

- `jobs`: `+ kind String(8) NOT NULL DEFAULT 'sms'` (`sms|mms`), `+ subject_enc LargeBinary NULL`, `+ mms_message_id_blind String(64) NULL`
  (HMAC of the MMSC Message-ID, for matching the phone's Sent copy).
- `messages`: `+ kind` (same), `+ subject_enc NULL`, `+ participants_enc NULL` (JSON list of other group addresses, encrypted),
  `+ mms_message_id_blind NULL` (indexed with `device_id`), `+ parts_pending Integer NOT NULL DEFAULT 0`.
- `attachments` (one row per *use*):
  `id`, `account_id` (FK cascade), `job_id` (FK cascade, NULL), `message_id` (FK cascade, NULL), `device_id` (FK cascade, NULL),
  `ordinal`, `role` (`content|thumb`), `thumb_of` (attachment id, NULL), `content_type` (allow-listed, plaintext), `size` (plaintext
  bytes), `name_enc`, `digest_enc` (SHA-256, **encrypted**: a plaintext hash would let a DB reader confirm a known file),
  `blob_id` (NULL while an inbound part is pending), `state` (`staged|ready|pending|missing`), `created_ts`, `expires_ts` (staged only).
  A row with neither `job_id` nor `message_id` is a staged web upload.
- `attachment_blobs`: `blob_id` PK, `account_id`, `data` (ciphertext; `LargeBinary().with_variant(LONGBLOB, "mysql")` because MySQL
  `BLOB` stops at 64 KiB), `size`, `created_ts`. Several `attachments` rows may share one blob (one upload sent to 5 recipients = 5
  job rows, 1 blob). A blob with no referencing `attachments` row is deleted: immediately in the same transaction by the delete paths,
  and by a scheduler sweep (every 10 min) as a backstop.
- Encryption: `EnvelopeCrypto.encrypt(plain, aad=b"blob|" + blob_id)`; `name_enc`/`digest_enc` with `aad = attachment id`. Key rotation
  re-wraps the 60-byte data-key header only (existing `rotate`).
- Repository: new `AttachmentsRepo` and `BlobStore` (`put`, `get`, `delete`, `delete_orphans`), named operations only (Firestore rule).
  MySQL `max_allowed_packet` (64 MiB default in 8.0) is above our caps; noted in `self-hosting.md`.

### 3.2 Limits and configuration

| Setting | Default | Applies to |
|---|---|---|
| `MMS_ENABLED` | `true` | server-wide kill switch (receive storage and send) |
| `MMS_MAX_ATTACHMENT_BYTES` | 2 MiB | one `POST /api/v1/attachments` body |
| `MMS_MAX_ATTACHMENTS` | 10 | attachments per outbound MMS |
| `MMS_SEND_FALLBACK_LIMIT` | 300 KiB | total when the SIM's carrier limit is unknown |
| `MMS_MAX_PART_BYTES` | 8 MiB | one inbound part `PUT` (equals today's device upload cap) |
| `MMS_MAX_MESSAGE_BYTES` | 16 MiB | all parts of one inbound MMS |
| `MMS_QUOTA_BYTES` | 1 GiB | ciphertext per account; over quota: inbound parts are refused `507 quota_exceeded` (text kept, part `missing`), sends refused `422 quota_exceeded` |
| `MMS_STAGED_TTL_S` | 86400 | an unreferenced staged upload is purged |
| `LEASE_MMS_S` | 600 | lease for MMS jobs (download + encode + MMSC round trip exceed 120 s) |
| `MMS_SEND_RATE_PER_HOUR` | 30 | per account, on top of `SEND_RATE_PER_MIN` (carriers block bulk MMS) |

**Body-size caps.** The app-wide 1 MiB `MAX_CONTENT_LENGTH` stays. Exactly two routes get a larger, route-specific cap checked from
`Content-Length` before reading (and enforced while streaming): `POST /api/v1/attachments` (`MMS_MAX_ATTACHMENT_BYTES`) and
`PUT /api/v1/device/messages/{id}/parts/{ordinal}` (`MMS_MAX_PART_BYTES`). `POST /api/v1/device/messages` keeps 8 MiB (it now carries
only MMS metadata, never bytes). Bodies are raw bytes (`application/octet-stream`), never base64 in JSON (33 % overhead, memory).

**Total send size check.** Server-side: sum of attachment sizes + UTF-8 text + 2 KiB estimated PDU/SMIL overhead must be
`<= sims[sub].mms_max_bytes` (from the heartbeat) or `MMS_SEND_FALLBACK_LIMIT`; else `422 mms_too_large` with `detail` =
the limit. The phone re-checks the real PDU length.

### 3.3 Content types and sniffing

- **Send allow-list:** `image/jpeg`, `image/png`, `image/gif`, `image/webp`*, `video/mp4`, `video/3gpp`, `audio/mpeg`, `audio/mp4`,
  `audio/aac`, `audio/amr`, `text/vcard` (`text/x-vcard`), `text/plain`. (*WebP is converted to JPEG by the web app, because many
  handsets do not render it; the API accepts it as given.) HEIC is refused (`422 unsupported_type`, hint: convert); browsers other
  than Safari cannot decode it, so the web app cannot downsize it.
- **Sniffing:** a small magic-byte table (JPEG `FF D8 FF`, PNG, GIF87a/89a, RIFF-WEBP, ISO-BMFF `ftyp` brands for mp4/3gp/m4a,
  ID3/MPEG frame sync, `#!AMR`, ADTS, `BEGIN:VCARD`); declared type must agree with the sniffed family, else `422 type_mismatch`.
  No libmagic, no media decoding on the server.
- **Inbound:** any type is stored (it is the user's own message), but the stored `content_type` is the sniffed allow-listed type or
  `application/octet-stream`. `image/svg+xml`, `text/html`, XML and anything script-capable are always stored as octet-stream.
- **Filenames:** encrypted at rest; when served, passed through the shared display sanitiser (`docs/test-vectors-sanitize.json`),
  path separators and control chars removed, max 100 chars, RFC 6266 `filename*=UTF-8''...` encoding.

### 3.4 Client API (session or token)

- `POST /api/v1/attachments` (scope `send`; session needs CSRF). Raw body; headers `Content-Type`, optional
  `X-Filename` (percent-encoded UTF-8). Rate limit 30/min per account. `201 {"id","content_type","size","expires_ts"}`. Errors
  `413 payload_too_large`, `422 unsupported_type|type_mismatch|empty`, `422 quota_exceeded`.
  Optional `?thumb_of=<id>` uploads a browser-made thumbnail (≤ 64 KiB JPEG) for a staged attachment.
- `DELETE /api/v1/attachments/{id}`: remove a staged upload (the chip's "x"); `409 in_use` once referenced by a job.
- `POST /api/v1/messages` gains `attachments: ["<staged id>", ...]` and optional `subject` (≤ 40 chars). With attachments the job is
  `kind=mms`; `text` may be empty. Multi-recipient (`to` list) creates one MMS job per recipient sharing the blobs. New errors:
  `422 unknown_attachment|mms_too_large|too_many_attachments`, `409 device_lacks_mms` (device has no `mms_send` cap or Beta toggle off),
  `403 mms_disabled`. Idempotency unchanged (`Idempotency-Key`), and a replay does not consume the staged ids twice.
- `GET /api/v1/attachments/{id}` (scope `read`): plaintext bytes for the owner only (`404` otherwise, same IDOR rules as messages;
  device-bound tokens see only their device). Response headers (the global `after_request` must **not** overwrite these):
  `Content-Type` = stored type; `Content-Disposition: inline` only for image/audio/video allow-listed types, else `attachment`;
  `Content-Security-Policy: sandbox; default-src 'none'; img-src 'self'; media-src 'self'`; `X-Content-Type-Options: nosniff`;
  `Cross-Origin-Resource-Policy: same-origin`; `Cache-Control: private, no-store`; `Accept-Ranges: bytes` with `Range` support
  (video seeking). `?thumb=1` returns the thumbnail if one exists (`404` otherwise).
- `GET /api/v1/messages` and `/conversations` entries gain `kind`, `subject`, `participants` (group only) and
  `attachments: [{"id","content_type","size","name","state","has_thumb"}]` (never bytes). `state=pending` renders as "arriving".
- Admin endpoints never list attachments, names or types. `GET /api/v1/admin/overview` may show total attachment bytes per server only.
- Webhooks: `message.received|sent|failed` carry `message.kind`, `message.subject` and `message.attachments` metadata with a `url`
  (`PUBLIC_URL/api/v1/attachments/{id}`, needs a `read` token); content never travels in the webhook. Template variable
  `{{attachment_count}}`.
- Events: `message.updated {"id","reason":"parts"}` when an inbound MMS's last part arrives.

### 3.5 Device protocol

- **Capabilities.** Heartbeat and register accept `caps` (`["mms_recv","mms_send"]`; `mms_send` only while the phone's Beta toggle is
  on) and `sims[].mms_max_bytes`. `GET /api/v1/devices` shows them; the web uses them for the size meter.
- **Manifest (`jobs/pull`).** For `kind=mms` the signed manifest adds
  `"kind":"mms","subject":...,"attachments":[{"id","content_type","size","sha256","name"}]` (still compact, sorted keys, signed with
  `X-Manifest-Signature`). Because each `sha256` is inside the signed manifest, the attachment bytes are integrity-bound to the server
  key without signing large bodies. `kind` absent = `sms` (backward compatible). An MMS job is leased only to a device with
  `mms_send` (D12); otherwise it stays queued and expires `failed(device_lacks_mms)` at TTL, and `POST /messages` already refuses it
  up front.
- **`GET /api/v1/device/jobs/{job_id}/attachments/{attachment_id}`** (device, signed; empty body hash). Allowed only for the leasing
  device while the lease is live (`403 not_leasing_device`, `410 lease_expired`). Returns plaintext bytes; the phone checks length and
  SHA-256 against the manifest.
- **Report** gains optional `mms_message_id` (≤ 128 chars) and `reason` codes `mms_error_*`, `mms_rejected_<n>`, `mms_too_large`,
  `attachment_download_failed`, `interrupted_before_send`. The server stores `mms_message_id_blind`.
- **Inbound metadata:** `POST /api/v1/device/messages` items gain `kind:"mms"`, `subject`, `participants` (≤ 20), `mms_message_id`,
  and `parts: [{"ordinal","content_type","size","name","role","thumb_of"?}]` (≤ 20 parts, text parts go in `body`). Server stores
  the message with `parts_pending = len(parts)` and `pending` attachment rows, and answers per item, besides `acked`,
  `"parts_needed": {"<device_msg_id>": [ordinals]}`. Re-upload of the same item returns the still-missing ordinals (resumable).
  A tombstoned `device_msg_id` is acked with `parts_needed: []` (deleted messages never come back, parts included).
  **Sent-copy matching:** an `out` MMS upload whose `mms_message_id` blind equals a job's on the same device is the job's own
  copy: not stored, counted in `matched`, `parts_needed: []`.
- **`PUT /api/v1/device/messages/{device_msg_id}/parts/{ordinal}`** (device, signed: the body SHA-256 is part of the signature
  string, which also authenticates the bytes). Raw body ≤ `MMS_MAX_PART_BYTES`. `200 {"stored":true}` or `{"duplicate":true}`;
  `404` unknown message/ordinal, `410 deleted` (tombstoned: phone drops it), `413`, `422 size_mismatch`, `507 quota_exceeded`.
  The phone may also `PUT ... /parts/{ordinal}/missing` when the provider part is gone (user deleted it on the phone): the row becomes
  `missing`, shown as "not available".
- Rate limits: part PUT 120/min per device; attachment GET 60/min per device.

### 3.6 Deletion, retention, device removal

- `DELETE /api/v1/messages/{id}` and `POST /conversations/delete` delete the message/job rows; `attachments` rows cascade; blobs
  without references are deleted in the same transaction. Tombstones (task 55) already key on `device_msg_id`, which covers MMS.
  For a deleted MMS *job* the tombstone uses `mms_message_id_blind` (exact) instead of the body-hash heuristic.
- Staged uploads are purged after `MMS_STAGED_TTL_S`. Retention otherwise follows messages (no separate attachment retention).
- Device removal and account deletion: FK cascades remove attachment rows; the removal transaction ends with `delete_orphans` for
  that account, so blobs really go (the "really deletes" rule, §13 of the base spec). `docs/device-removal.md` gains a line.
- Backups taken by the operator contain ciphertext only; the master key protects them as for message bodies.

---

## 4. Threat notes (delta)

- **XSS through attachments:** never rendered same-origin as a document: `sandbox` CSP + `nosniff` + `attachment` disposition for
  anything not image/audio/video; SVG/HTML stored as octet-stream; images shown via `<img src="/api/v1/attachments/..">` (same-origin,
  allowed by the existing `img-src 'self'`). The Conversations page adds `blob:` to `img-src`/`media-src` for local previews only.
- **SSRF:** the server never fetches URLs for MMS (no MMSC access, no link previews); `Content-Location` values are names, not URLs.
- **Decompression/parsing bombs:** the server parses nothing but magic bytes. The phone decodes images only for thumbnails with
  `ImageDecoder` target size (no full-resolution decode).
- **Path traversal:** filenames never touch a filesystem (DB blob store; the phone's out-files are named by job id).
- **IDOR:** add attachment routes to `server/tests/test_idor_matrix.py` (other account, device-bound token, admin, device not leasing).
- **Privacy:** the browser re-encode strips EXIF/GPS from sent photos; a "send original" option is not offered in the MVP.
- **Logs:** never log names, types per message, digests or Message-IDs; sizes only in aggregate.

---

## 5. Web design

**Entry points (all three end in the same compose state):**
1. Drop files on the **open thread** (the whole right pane is the drop target while dragging; a dashed overlay says
   "Drop to attach — sending to +61 4xx xxx 678 from SIM 1").
2. Drop files on a **conversation row** or a **contact row** in the left list: opens that thread with the files attached
   (no send without an explicit click).
3. **Attach** button (paper clip, `<input type=file multiple accept="image/*,video/*,audio/*,.vcf">`) and **paste** (`Ctrl+V` of an
   image in the compose box). Drag-and-drop is never the only way.

**Compose with attachments.** Files appear as chips above the text box: thumbnail (from `URL.createObjectURL`), name, final size,
remove "x". A size meter below: "412 KB of 1 MB (SIM 1 carrier limit)" (limit from `sims[].mms_max_bytes`, fallback label
"300 KB, carrier limit unknown"). Optional subject field behind "Add subject". The send button reads "Send MMS". The "Beta" badge
shows while the device's MMS send is Beta.

**Fitting the limit (D8)** in a `Worker`-free, main-thread-chunked helper `mmsfit.js` (pure functions + a canvas adapter, unit-tested
in Node with a fake canvas):
- JPEG/PNG/WebP: `createImageBitmap(file, {imageOrientation:"from-image"})`, scale to longest side 1600 → 1280 → 1024 → 800 → 640,
  JPEG quality 0.85 → 0.6, stop at the first result that fits the remaining budget (budget = limit − text − 2 KiB − other parts).
  PNG with transparency is flattened on white. Output strips metadata.
- GIF: sent as-is if it fits (re-encoding loses animation), else refused with "GIF too large for MMS (max N KB)".
- Video/audio/vCard/other: no transcoding in the MVP; refused before upload if over budget, with the exact limit.
- Thumbnail (≤ 320 px JPEG) uploaded with `?thumb_of=` for images and the first video frame where the browser can draw it.

**Upload and send.** Each chip uploads as soon as it is fitted (`XMLHttpRequest` for upload progress; a ring on the chip). Send is
enabled when all chips are `ready`. Errors per chip: too large, unsupported type, quota, network (retry button). Removing a chip
deletes the staged upload. Sending posts `POST /api/v1/messages`; the thread shows the bubble immediately with `queued → leased →
sent/failed` like SMS, failure reason in plain language (e.g. "Mobile data is off on the phone: MMS needs mobile data").

**Received MMS display.** In the bubble: images as thumbnails (lazy, `loading="lazy"`, `alt="Image from <name or masked number>,
240 KB"`), video/audio with native controls and `preload="none"`, other files as a download chip (sanitised name, size, type icon from
`icons.js`), vCard as "Contact card" chip (download only). Subject in bold above the text. Group MMS: a small "Group · 3 people" line
listing participants (contact names where synced). `pending` parts show a skeleton "Arriving from phone…"; `missing` shows "Not
available (removed on the phone)".

**Lightbox.** Clicking an image opens a `<dialog>` lightbox: full image from `/api/v1/attachments/{id}`, previous/next within the
thread (arrow keys), Download, Close (Esc), focus trapped and restored, `aria-label` with position "2 of 5".

**Accessibility.** Drop overlay announced through an `aria-live="polite"` region ("3 files attached, 1.2 MB, over the limit by 200
KB"); chips are buttons with labels; progress has `role="progressbar"`; keyboard path covers attach, remove, send, lightbox; colour is
never the only error signal.

**Mobile/narrow.** No drag-and-drop; Attach button and paste; `capture` not forced (the user picks camera or gallery). Chips wrap,
lightbox is full-screen with swipe-free buttons.

**Extensions** later reuse `mmsfit.js` and the two-step API; nothing extension-specific now.

Files: `conversations.js` (drop targets, rendering), new `attachmodel.js` (chip state machine, budget arithmetic: pure, unit-tested),
`mmsfit.js`, `lightbox.js`, `compose.js` (send with ids), templates `conversations.html`, `_icons.html`.

---

## 6. Android design

**Permissions.** `READ_SMS` (already declared; becomes **required for MMS receive**, still optional for the app as a whole),
`SEND_SMS` (already), **`RECEIVE_MMS` new, optional** (only the early wake-up; same SMS permission group, so once Receive SMS is
granted Android grants it without a second dialog, but it must still be requested, and restricted settings may apply). Nothing else:
no `WRITE_SMS`, no network-state changes (the platform MMS service owns the APN).

**Components.**
| Component | Role |
|---|---|
| `MmsPushReceiver` | Manifest receiver for `WAP_PUSH_RECEIVED`, `mimeType application/vnd.wap.mms-message`, `android:permission="android.permission.BROADCAST_WAP_PUSH"`. Reads only the PDU type byte (0x82 notification-ind). Enqueues unique work `mms-scan` with the delay ladder (§2.1). Never downloads. |
| `MmsObserver` | `ContentObserver` on `content://mms-sms/` (descendants), debounced 5 s, registered while the process lives (like `AndroidContactsWatcher`). Triggers `mms-scan`. |
| `AndroidMmsSource` | Keyset-paged reader over `content://mms` (`date` seconds × 1000, `_id`), `msg_box in (1,2)`, `m_type in (132,128)`, with `/addr` and `/part` metadata. Behind an interface (`MmsSource`) for JVM tests. |
| `MmsScanWorker` | Finds MMS newer than the local MMS cursor (and the server cursor on a `sync` doorbell), writes them to `mms_outbox`, schedules upload. Re-checks `m_type=130` rows later (gives up after 24 h). |
| `mms_outbox` (Room, `gw_inbound.db`, `secure_delete`) | One row per MMS: `device_msg_id`, metadata (encrypted like the SMS outbox), provider part `_id`s and per-part state. **Stores no copies of part bytes**: they are streamed from the provider at upload time. Cap 1,000 rows, oldest dropped with the existing banner. |
| `MmsUploadWorker` | `POST /device/messages` (metadata), then for each `parts_needed` ordinal: thumbnail (images: `ImageDecoder` to 320 px, JPEG 70) and part `PUT`. Two-pass stream: hash, then send. History parts need an unmetered network by default (setting "Upload MMS attachments of older messages on Wi-Fi only", default on); live inbound parts go on any network. Same error handling table as SMS (422 parks, 429 waits, 401 wipe rules). |
| `MmsSendRunner` (inside `SendWorker`) | For `kind=mms` manifests: see below. |
| `MmsPduEncoder`, `SendConfParser`, `Smil` | Pure Kotlin, JVM-tested. |
| `MmsFileProvider` | `FileProvider` subclass (distinct authority) for `mms-out/` only. |
| `SmsResultReceiver` | Gains the MMS sent action; parses `EXTRA_MMS_DATA`, `EXTRA_MMS_HTTP_STATUS`. |
| `HeartbeatCollector` | Adds `caps` and per-SIM `mms_max_bytes` (`createForSubscriptionId(sub).carrierConfigValues`). |
| Settings | "MMS sending (Beta)" toggle per phone; MMS receive follows READ_SMS; permission rows in the checklist. |

**Send sequence (at-most-once preserved).**
1. Verify manifest signature; `ledger.start(jobId, total=1, phase="DOWNLOADING")`.
2. Download each attachment (signed GET), verify size + SHA-256, write to `noBackupFilesDir/mms-out/<job>/`.
   Any failure → delete files, report `failed(attachment_download_failed)`. Safe: nothing was handed to the radio.
3. Encode PDU, check `len <= mms_max_bytes` → else `failed(mms_too_large)`.
4. `ledger` phase `STARTED` (persisted) **before** calling `sendMultimediaMessage`; then call it with the FileProvider Uri, an explicit
   mutable PendingIntent carrying the job id. Phase `DISPATCHED` right after the call returns.
5. Callback → parse → ledger desired `sent`/`failed` → report (existing `ReportWorker` path, idempotent).
6. Delete `mms-out/<job>/` on callback; a startup sweep deletes leftovers older than 1 h.

Crash/restart: phase `DOWNLOADING` → report `failed(interrupted_before_send)` (never sent, so this is true, and the user can resend).
Phase `STARTED`/`DISPATCHED` without a callback → **never resent**; the server's lease expiry makes it `unknown` (§14a). No callback
within the lease is also `unknown`. A late callback still reports the truth.

**Sending limits.** MMS sends count against the phone-local limiter (`SendLimiter`) as 1 send each, plus at most 1 MMS in flight at a
time (the MMS service serialises anyway).

**Tests that run on the JVM.**
- PDU encoder: golden hex vectors in `docs/test-vectors-mms.json` (text-only, 1 JPEG, JPEG + text + subject with UTF-8, 3 parts,
  long filename sanitising), and round-trip decode with AOSP `mmslib` `PduParser` vendored under `src/test` (Apache-2.0, with its
  NOTICE) asserting headers and parts.
- `SendConfParser`: OK, rejected statuses, truncated input.
- MMS `device_msg_id` derivation: shared vectors (same file).
- `AndroidMmsSource` mapping via a fake row interface: inbox/sent, group addr types, own-number removal, `m_type=130` skipped,
  seconds-to-ms, SMIL ignored.
- `MmsScanWorker`/`MmsUploadWorker` state machines with a fake `GatewayApi`: `parts_needed` resume, tombstone `410`, `missing`,
  quota `507`, 413 handling, 401 wipe rules.
- `MmsSendRunner` with fakes: phase transitions, crash in each phase, size check, sha mismatch, callback codes → reasons.
- Heartbeat `caps`/`mms_max_bytes` serialisation.

**Needs hardware (S25, user's SIM/carrier)** — the M0 spike and manual checks: receive via default app then read parts with
`READ_SMS`; `WAP_PUSH_RECEIVED` actually delivered to us on Samsung; send text+JPEG and confirm MMSC acceptance; whether the Sent copy
appears in Samsung Messages/Google Messages; carrier `maxMessageSize`; mobile data off; Wi-Fi only; dual SIM on SIM 2; RCS-active
contact; group MMS receive; video receive; behaviour after reboot with work pending.

---

## 7. Docs and test vectors

- `docs/api.md`: new headings `POST /api/v1/attachments`, `DELETE /api/v1/attachments/{id}`, `GET /api/v1/attachments/{id}`,
  `GET /api/v1/device/jobs/{job_id}/attachments/{attachment_id}`, `PUT /api/v1/device/messages/{device_msg_id}/parts/{ordinal}`
  (and `/missing`), manifest/report/upload/heartbeat field additions, the request-size paragraph (two route caps), errors.
  `test_api_docs.py` enforces the headings.
- `docs/android.md`: replace "MMS ... is out of scope" with an "MMS" section: what is read, what is never possible without the
  default role (§2.1 list), Beta send, mobile-data requirement, RCS statement, permissions.
- `docs/test-vectors-mms.json` (same shape as the other vector files: `description`, then arrays): `pdu_encode` (inputs, expected
  hex), `send_conf` (hex → status, message id), `device_msg_id` (fields → hex), `sniff` (first bytes → type family). Python reads
  `sniff`; Kotlin reads all.
- `docs/self-hosting.md`: new env vars, MySQL packet note, storage sizing.
- `docs/device-removal.md`: attachments are purged with the device.
- Base spec §3/§12: point to this document.

---

## 8. Task breakdown (order and size: S ≤ ½ day, M ≈ 1 day, L ≈ 2-3 days)

| # | Task | Size | Depends |
|---|---|---|---|
| **M0** | **S25 spike** (throwaway debug screen in the app): read a received MMS's parts with READ_SMS; receive `WAP_PUSH_RECEIVED`; send text+JPEG via a hand-built PDU (from the encoder's first cut) on SIM 1 and SIM 2; record `maxMessageSize`, Sent-copy visibility, data-off result. **Go/no-go for send.** | M | — |
| M1 | Android `MmsPduEncoder` + `SendConfParser` + vectors file (pdu, send_conf, device_msg_id) | M | (feeds M0) |
| S1 | Migration 0015 (D19), repos (`AttachmentsRepo`, `BlobStore` DB impl), orphan sweep, cascade tests on 3 backends | L | — |
| S2 | `POST/DELETE/GET /api/v1/attachments`, sniffing, caps, quota, serving headers + `after_request` exemption, IDOR matrix | M | S1 |
| S3 | MMS jobs: `POST /messages` attachments/subject, size check vs caps, `kind` in manifest, `mms_send` gating, MMS lease, device attachment GET, report fields, `mms_message_id_blind` | L | S1 |
| S4 | Inbound MMS: device metadata upload, `parts_needed`, part PUT/missing, Message-ID matching, tombstones, `message.updated`, webhooks metadata | L | S1 |
| S5 | Deletion/device-removal/account purge paths + tests; staged TTL sweep | S | S2-S4 |
| W1 | `attachmodel.js` + `mmsfit.js` (pure, Node tests) | M | — |
| W2 | Drop targets, chips, paste, progress, send, errors in Conversations | M | S2, S3, W1 |
| W3 | Rendering received/sent attachments, lightbox, group line, pending/missing states, a11y pass | M | S4 |
| A1 | Heartbeat `caps`/`mms_max_bytes`, Beta toggle, permission row for RECEIVE_MMS | S | S3 |
| A2 | `MmsSendRunner`, FileProvider, result receiver, ledger phases, JVM tests | L | M0 go, M1, S3 |
| A3 | `AndroidMmsSource`, `MmsPushReceiver`, `MmsObserver`, `mms_outbox`, `MmsScanWorker`, sync doorbell integration | L | S4 |
| A4 | `MmsUploadWorker` (metadata, thumbnails, two-pass part PUT, Wi-Fi-only history parts) | M | A3 |
| D1 | `api.md`, `android.md`, `self-hosting.md`, `device-removal.md`, base-spec pointer | S | as each lands |
| E1 | Hardware acceptance on the S25 (list in §6) appended to `docs/acceptance-phase1.md` | M | all |

Suggested order: M0+M1 first (they decide whether send is in at all), then S1 → S4/W1 in parallel with A3, then S2/S3 → W2/A2, W3,
A4, S5, docs, E1. Receive (S4, A3, A4, W3) can ship even if M0 says no-go for send.

---

## 9. Stage 2 (default SMS app) — what it changes

Becoming the default SMS app (`RoleManager.ROLE_SMS`) would let the app: receive `WAP_PUSH_DELIVER` and download MMS itself (no
waiting for another app, immediate upload, including messages the other app would not auto-download); request and receive delivery
reports (→ `delivered` for MMS); write/delete/mark-read in the provider (phone-side delete sync, read sync); read restricted
(E2EE RCS) rows on newer Android; send group MMS that appear correctly threaded. The MVP design is compatible: the provider reader,
outbox, upload protocol, attachments model, manifest and job states stay; stage 2 adds a downloader in front of the same outbox and
a provider writer. Nothing in the MVP needs undoing.

---

## 10. Risks and open questions

**Risks**
1. Carrier MMSC rejects our PDU or the S25's MMS service behaves differently from AOSP (mitigation: M0 go/no-go, Beta label,
   precise failure reasons).
2. Sent copy not shown on the phone (Samsung build may not persist, or the default app ignores rows it did not create): the user
   sees the MMS only in the web app. Documented; stage 2 fixes it.
3. Carrier limit unknown or tiny (300 KiB fallback): photos are visibly compressed. Acceptable for MMS.
4. MMS needs mobile data: users on Wi-Fi with data off get failures. Clear message, no workaround.
5. Inbound latency depends on the default app's download; auto-download off means we never see the content.
6. Android upgrades (16/17) restricting provider rows (RCS E2EE now; possibly more later) [S7].
7. Storage growth on small self-hosted servers (quota, sizing doc).
8. Group MMS shown in the sender's thread, not a true group thread, until group threads are designed.

**Open questions only the user can answer** (answered 2026-12-25: D13-D18; Q2/Q3 are hardware facts for M0)
1. **Ship MMS send in the MVP as "Beta" (default off per phone), or hold send until stage 2 and ship receive only?**
   (Recommendation: Beta, if M0 passes on your S25 and carrier.)
2. Which carrier(s)/SIMs will be used (for M0 and the size limit), and is mobile data always on for the gateway phone?
3. Is the S25's default messaging app Samsung Messages or Google Messages, and is RCS ("Chats") on? (Affects Sent-copy visibility
   and what appears in the provider.)
4. Defaults: per-account quota 1 GiB and inbound part cap 8 MiB OK? Any retention limit for attachments (e.g. delete attachments
   older than N days but keep text)?
5. Should history import ("Upload existing messages", Resync) include MMS attachments by default, and Wi-Fi-only for those?
6. Sent photos are always re-encoded (EXIF/GPS stripped, downscaled). Is a "send original" option ever wanted?
7. Group MMS: is "shown in the sender's thread with a participants line" acceptable for the MVP, with group send deferred?
8. MMS delivery reports (`delivered`) — needed in the MVP (requires parsing `m-delivery-ind` pushes, extra work and carrier-dependent),
   or acceptable to stop at `sent`?

**Recommendation.** MVP = MMS **receive** (standard) + MMS **send** as Beta behind a per-phone toggle, gated by the M0 spike on the
S25; web drag-and-drop/paste/attach with browser-side fitting; no delivered state, no group send. Defer to stage 2: own MMS download,
delivery reports, phone-side delete/read sync, group threads and group send.

---

## 11. Sources

- [S1] Android reference, `Telephony.Sms.Intents` (`WAP_PUSH_DELIVER_ACTION`, `WAP_PUSH_RECEIVED_ACTION`, `SMS_RECEIVED_ACTION`):
  https://developer.android.com/reference/android/provider/Telephony.Sms.Intents
- [S2] Android, implicit broadcast exceptions (lists `SMS_RECEIVED_ACTION`, `WAP_PUSH_RECEIVED_ACTION`):
  https://developer.android.com/develop/background-work/background-tasks/broadcasts/broadcast-exceptions
- [S3] Android reference, `SmsManager` (`sendMultimediaMessage`, `downloadMultimediaMessage`, `MMS_ERROR_*`, `EXTRA_MMS_DATA`,
  `EXTRA_MMS_HTTP_STATUS`, `getCarrierConfigValues`, `MMS_CONFIG_MAX_MESSAGE_SIZE`):
  https://developer.android.com/reference/android/telephony/SmsManager
- [S4] `MmsServiceBroker` permission checks (`SEND_SMS` "Send MMS message" + app-op; `RECEIVE_MMS` "Download MMS message"), as
  seen in framework commit diffs (fork of AOSP, verify on target version):
  https://gitlab.e.foundation/e/os/android_frameworks_base/-/commit/7fc726193f4e59936c63fa11ac5908bddd768ef1 ;
  AOSP MmsService: https://android.googlesource.com/platform/packages/services/Mms/+/refs/heads/main/src/com/android/mms/service/MmsService.java
- [S5] AOSP `SendRequest.java` (`persistIfRequired` → `Telephony.Mms.Sent`, `readPduFromContentUri(..., MMS_CONFIG_MAX_MESSAGE_SIZE)`,
  send-conf status handling, `EXTRA_MMS_DATA`):
  https://android.googlesource.com/platform/packages/services/Mms/+/refs/heads/main/src/com/android/mms/service/SendRequest.java
- [S6] klinker41/android-smsmms (Apache-2.0): https://github.com/klinker41/android-smsmms
- [S7] SyncTech, "Why are some messages missing from the backup?" (E2EE RCS "Restricted", Android 17, `READ_RESTRICTED_MESSAGES`):
  https://www.synctech.com.au/faqs/why-are-some-messages-missing-from-the-backup/
- [S8] SyncTech, "Why are my outgoing RCS messages not being backed up?": https://www.synctech.com.au/?p=2295
- [S9] AOSP `SmsApplication.java` (`shouldWriteMessageForPackageAsUser` returns `!isDefaultSmsApplicationAsUser(...)`):
  https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/telephony/common/com/android/internal/telephony/SmsApplication.java
- Provider column names (`content://mms`, `/addr`, `/part`, `m_type`, `msg_box`, addr `type` 137/151/130/129): `Telephony.Mms`,
  `Telephony.Mms.Addr`, `Telephony.Mms.Part`, and OMA MMS Encapsulation 1.2 header values (`PduHeaders`); to be confirmed against
  the S25's provider in M0.
