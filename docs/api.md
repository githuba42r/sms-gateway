# SMS Gateway HTTP API

Reference for every `/api/v1` endpoint, the device protocol (signing, doorbell, manifest) and the webhook format.
Self-hosting is covered in [self-hosting.md](self-hosting.md).

**Roles are disjoint.** An `admin` account manages the *server* only (users, devices as metadata, Firebase/FCM/SMTP
settings, the audit log). A `user` account owns devices, messages, API tokens and webhooks. An administrator (session or
a token that predates the split) calling any user feature (pairing, devices, messages, conversations, search, contacts, webhooks,
tokens) gets `403 {"error":"admin_cannot_use_user_features"}`; a user calling any `/api/v1/admin/*` route gets
`403 {"error":"admin only"}`. Whoever needs both uses two accounts. Admin responses never contain message content, synced contacts, SIM
numbers, webhook URLs or secrets, API-token values or pairing codes.

`server/tests/test_api_docs.py` fails if a route registered under `/api/v1` has no `### \`METHOD /path\`` heading in
this file (and if a heading names a route that no longer exists). Keep the headings in that exact form.

Contents: [Conventions](#conventions) | [Auth and session](#auth-and-session) | [Messages](#messages) | [Devices](#devices) | [Contacts](#contacts) |
[Webhooks](#webhooks) | [API tokens](#api-tokens) | [Account security](#account-security) | [Admin](#admin) |
[Phone sign-in](#phone-sign-in) | [Extension OAuth](#extension-oauth) | [Device protocol](#device-protocol) | [Doorbell](#doorbell-fcm-push) |
[Webhook format](#webhook-format-and-verification)

## Conventions

- Base URL: the server's `PUBLIC_URL`. All bodies and responses are `application/json` unless stated.
- Timestamps: `*_ts` fields are Unix seconds; `ts_ms` is Unix milliseconds. IDs are opaque strings.
- Errors are JSON `{"error": "<code or message>"}`, sometimes with `"detail"`. Framework-level 400/401/403/404/405/413
  also return JSON.
- **Request size**: a body above 1 MiB is refused with `413` before it is read (the device message upload,
  `POST /api/v1/device/messages`, allows 8 MiB; the contacts upload keeps its own 1 MiB cap). Exactly two raw-body MMS routes
  have their own cap, checked from `Content-Length` before reading and enforced while streaming: `POST /api/v1/attachments`
  (`MMS_MAX_ATTACHMENT_BYTES`, 2 MiB) and `PUT /api/v1/device/messages/{device_msg_id}/parts/{ordinal}` (`MMS_MAX_PART_BYTES`,
  8 MiB); both answer `413 payload_too_large`.
- **429**: `{"error":"rate_limited"}` with a `Retry-After` header (seconds). Limits are per server process and are listed
  per endpoint below.
- Phone numbers are normalised to E.164 using `DEFAULT_REGION`. API responses never return outbound numbers unmasked
  except where a field is named `address`, `to` or `sim_number` for the account that owns them. `to_masked` keeps the
  leading `+` and the last three digits (`+*********678`).

### Authentication kinds

| Kind | How | CSRF |
|---|---|---|
| **public** | none | none |
| **session** | cookie set by `POST /api/v1/auth/login` (HttpOnly, SameSite=Lax, Secure when `PUBLIC_URL` is https, 7 days; revocable, see below) | `X-CSRF-Token` header on every POST/PUT/PATCH/DELETE |
| **token** | `Authorization: Bearer smsgw_...` (an [API token](#api-tokens)) | not needed |
| **extension token** | a token of kind `extension` (from [Extension OAuth](#extension-oauth) only): Bearer **plus** the [key proof](#key-bound-tokens) headers; only the [allow-listed routes](#extension-token-allow-list) | not needed |
| **device** | signed request, see [Device protocol](#device-protocol) | not applicable |
| **link token** | one-time token in the JSON body (from an emailed link) | not needed (the token is the credential) |

Endpoints marked **session or token** accept either; with a token the scope must match (`send` or `read`) and, if the
token is bound to one device, only that device's data is visible. Endpoints marked **session** never accept tokens.
Missing or invalid credentials return `401 {"error":"authentication required"}`; a missing/wrong CSRF token on a session
write returns `403 {"error":"invalid CSRF token"}`. An account must be `active`.

**JSON bodies only.** Every endpoint reads a body only as a JSON object sent with `Content-Type: application/json`. The
sign-in endpoints (`/setup`, `auth/login`, `auth/login/firebase`, `auth/login/totp`, `auth/signup`) treat a form-encoded,
multipart or `text/plain` body as empty (`400`/`401`), so a cross-site HTML form can never sign a browser in (login CSRF).

**Own changes are confirmed by email; administrator edits are not.** Owner ruling 2026-12-27: a signed-in user's own change of the
display name, username, password, two-factor (on and off), the removal of the local password and the unlinking of a Google account
needs **no current password and no authenticator code**, but is applied only after the emailed link is approved
(`202 {"pending":true,"email":"j***@example.com","expires_in":28800}`; an unapproved change is dropped after 8 hours) when the account
has a verified address and outgoing mail works. Without either, the routes keep the current password (+ code with two-factor on)
and apply at once (`200`). Linking a Google account needs no email (the Google sign-in proves it); a new email address keeps its
verification link to the NEW address (8 hours). An administrator's edit of another account stays immediate and sends no email.
The approval calls are [below](#own-changes-approved-by-the-emailed-link).

**Session revocation.** The session cookie carries the account's *session epoch*. `POST /api/v1/account/sessions/revoke`,
a password change (`POST /api/v1/account/password`, or the CLI `reset-password`) and turning two-factor on or off (including
the emailed recovery link and the administrator's `disable-totp`) bump it: every other browser's cookie stops working at once
(`401`). The browser that made the change stays signed in. Logout clears only the calling browser's cookie.

## Auth and session

### `POST /setup`

First run only (not under `/api/v1`, listed for completeness). Creates the first administrator. **public**. Returns
`404` once any administrator exists. Body `{"username","password"}` (password 8-1024 chars; username may not start with
`firebase:`). `201` with the account (`id, username, role, status, created_ts`); `400` policy error; `409 username taken`.

### `GET /api/v1/auth/csrf`

**session.** `200 {"csrf_token": "..."}`; `401` without a session.

### `POST /api/v1/auth/login`

**public.** Rate limit 20/min per client IP (shared with the TOTP step).

- Local: `{"username","password"}`. Wrong credentials and locked accounts answer the same `401 {"error":"invalid credentials"}`
  (5 failures lock the account for 15 minutes). While **Google sign-in is required** (`google_required`, see
  [`PUT /api/v1/admin/auth`](#put-apiv1adminauth)) a non-administrator account that HAS a Google link answers
  `403 {"error":"google_required"}`, but only after a CORRECT password (wrong or unknown credentials keep the generic `401`, so the
  answer is no account oracle). Accounts without a Google link keep the password sign-in until they link one.
- Google/Firebase (when enabled under Settings, Authentication): `{"id_token":"<Firebase ID token>"}`, same as
  [`POST /api/v1/auth/login/firebase`](#post-apiv1authloginfirebase). `403 {"error":"pending_approval"}` or
  `403 {"error":"signup_disabled"}` for unknown/unapproved users.
- While **no administrator exists** every login answers `409 {"error":"setup_required"}`: `/setup` comes first.

Success: `200 {"account": {id, username, role, status, created_ts}, "csrf_token": "..."}` plus the session cookie.
When the account has TOTP enabled, the password step returns **no cookie**:
`200 {"totp_required": true, "challenge": "<token, valid 5 min>", "email_recovery": <bool, SMTP configured>}`;
finish with [`POST /api/v1/auth/login/totp`](#post-apiv1authlogintotp). A successful local sign-in (either step) of an account
without a Google link, while Google sign-in is offered, also carries `"link_google": true` (the web app then suggests linking one).

### `POST /api/v1/auth/login/firebase`

**public.** Body `{"id_token":"<Firebase ID token>"}`. The token is verified server-side with the *current* Firebase
project id as audience (editable at run time, no restart). Rate limit as for login. `200` as a normal login;
`401 invalid credentials` (Google sign-in off, bad token, blocked user); `403 pending_approval | signup_disabled |
google_email_unverified | invitation_expired`; `409 google_already_linked` (invitation claim by a linked Google account, below); `409 setup_required` (no administrator yet: Google can never create the first account).

`403 signup_disabled` also carries `"google_email": "g***@gmail.com"` (the caller's OWN Google address, masked) when the token has one.
An **invitation claim** (cookie `__Host-smsgw_invite_claim` when `PUBLIC_URL` is https, else `smsgw_invite_claim`; see [`POST /api/v1/auth/invite/claim`](#post-apiv1authinviteclaim)) changes the
evaluation order: (a) a Google uid already linked to an account is refused with `409 google_already_linked` (a Google account belongs
to ONE account server-wide; the invitation is NOT consumed, the cookie is cleared, which account holds it is not said; without a claim
the same token simply signs in to its owner); (b) else a valid claim links THAT invited account to
this Google user (needs `email_verified: true`, else `403 google_email_unverified`; the Google email need not equal the invited one;
the invitation is consumed atomically, so concurrent claims have one winner; a replaced, revoked, used or expired invitation or an
account no longer `invited` gives `403 invitation_expired`); (c) else an invited account whose address equals the verified Google
email links; (d) else the signup rules (`signup_disabled`). The claim is single use: the response clears the cookie on every
terminal outcome.

(b), (c) and a first-time Google signup (d) record the Google account as a **link** of the account (`google_links`: the Firebase
uid, the verified Google email encrypted, `via` `invitation` | `signup`) in the transaction that activates or creates the account;
audit `google.linked` (`via=...`, never the email). Every sign-in with a linked Google account updates its `last_used_ts`.

### `POST /api/v1/auth/invite/claim`

**public**, JSON only, no CSRF token (the invitation token is the credential). Rate limit 20/hour per client IP. Body `{"token": "<invitation token>"}`.
Checks that the invitation is live and its account is still `invited` **without consuming it**, then sets the claim cookie
`__Host-smsgw_invite_claim` (over a plain-http `PUBLIC_URL`: `smsgw_invite_claim`; the `__Host-` prefix makes browsers accept it only as `Secure`,
`Path=/` and without a `Domain`, so a sibling vhost on the same parent domain cannot plant or shadow it, and the unprefixed name is ignored
when `PUBLIC_URL` is https; signed with its own key and purpose, payload account id + token row id + expiry, never the raw token;
`HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age=600`, `Secure` when `PUBLIC_URL` is https; a new claim replaces an older one) and answers
`200 {"ok": true, "masked_email": "ph***@example.com", "next": "/login"}`. A dead token (unknown, used, expired, revoked, replaced, account
not invited) answers the same `400 {"error":"invalid_or_expired", ...}` as [`invite/accept`](#post-apiv1authinviteaccept). The login page then
shows a banner and [`POST /api/v1/auth/login/firebase`](#post-apiv1authloginfirebase) consumes the claim. While no administrator exists: `409 setup_required`.

### `DELETE /api/v1/auth/invite/claim`

**public**, no CSRF. Clears the claim cookie (under the same deployment-specific name as above): `200 {"ok": true}` (used by the login page's Cancel).

### `GET /api/v1/auth/firebase-config`

**public.** `200 {"enabled": false}` or `{"enabled": true, "config": {apiKey, authDomain, appId, projectId, messagingSenderId?}}`:
only the public web config that Firebase itself publishes in every web app. Used by the login page.

### `POST /api/v1/auth/login/totp`

**public.** Rate limit shared with login. Body `{"challenge", "code"}` or `{"challenge", "recovery_code"}`.
`200` as a normal login (plus `recovery_codes_remaining` when a recovery code was used); `401 {"error":"invalid credentials"}`
or a challenge error (`invalid_challenge`, expired).

### `POST /api/v1/auth/login/totp/email-recovery`

**public** (needs the half-login `challenge`). Body `{"challenge"}`. Always `202 {"ok":true,"message":...}` for a valid
challenge, whether or not a verified email or SMTP exists (a link valid 30 minutes is sent only if both do).
`401` for an invalid challenge. Limits: 10/h per IP, 3/h per account.

### `POST /api/v1/auth/logout`

`200 {"ok": true}`. Clears the cookie session.

### `POST /api/v1/auth/signup`

**public.** Needs `SIGNUP_ENABLED=true` (else `403 {"error":"signup disabled"}`). Rate limit 5/hour per IP.
Body `{"username","password","email"}`. `201 {"status": "unverified"|"pending"|"active", "message": "..."}`; the answer is
identical when the email is already in use (no enumeration). `400` invalid input; `409 setup_required` (no admin yet) or
`409 username taken`; `403 {"error":"google_required"}` while Google sign-in is required (sign up with Google instead). With SMTP configured a 24 h verification link is emailed first (status `unverified`); then the account
is `pending` (admin approval) or `active` per `SIGNUP_REQUIRES_APPROVAL`.

### `POST /api/v1/auth/invite/accept`

**link token.** Rate limit 30/min per IP. Body `{"token","password"}`. `200 {"account": {...}, "csrf_token"}` and a signed-in
session. `400 {"error":"invalid_password"}` (policy; the token stays valid) or `400 {"error":"invalid_or_expired"}`.
Invitations last 7 days. While Google sign-in is required, a live invitation of a non-administrator answers
`403 {"error":"google_required"}` and nothing is consumed (accept it with "Continue with Google"); administrator invitations keep the password.

### `POST /api/v1/auth/verify-email`

**link token.** Rate limit 30/min per IP. Body `{"token"}`. `200` with the result of the verification (signup or email
change); `400 invalid_or_expired`.

### `POST /api/v1/auth/totp/recover`

**link token.** Rate limit 30/min per IP. Body `{"token"}` from the emailed recovery link. Disables TOTP and signs in:
`200 {"account", "csrf_token", "next": "/account/security?setup=1"}`; `400 invalid_or_expired` (also when the password
changed or TOTP was already off).

### `POST /api/v1/auth/password-reset/request`

**public.** "Forgot password?" on the login page. Body `{"identifier"}`: a username or an email address. Always
`200 {"ok": true, "message": "If an account with a verified email address matches, ..."}`, the same body whether or not an
account matches, has a local password and a verified email, is active, and whether or not SMTP is configured (no account
oracle). A one-time link `https://<PUBLIC_URL>/password-reset/<token>` is emailed only when all of those hold; it lasts 30
minutes, works once, is stored as a SHA-256 hash only (kind `password_reset`), and dies when a newer link is issued or the
password or email of the account changes. Administrators are included (their verified email is the recovery address);
accounts without a password (Google-only) never get one. `422 invalid` (missing, empty or longer than 254 characters);
`429 rate_limited` per IP (10/hour) and per identifier (3/hour, case-insensitive); at most 3 links an hour per account
(silently: the answer stays the same); `409 setup_required` while no administrator exists.

### `POST /api/v1/auth/password-reset/complete`

**link token.** Rate limit 30/min per IP. Body `{"token","new_password","confirm_password","code"?|"recovery_code"?}`.
`200 {"ok": true, "next": "/login"}`: the password is set, **every** browser session of the account ends (also the calling
one), the login lockout is cleared, the link is used up, the owner gets a notice email and the audit log records
`account.password.reset` (never the password or token). Checked in this order: `400 invalid_or_expired` (bad, used or expired
link, or the password, email or status of the account changed since); `422 password_mismatch` (missing or different
`confirm_password`); `422 invalid_password` (policy, with `detail`). With TOTP on: `401 totp_required` (no code sent: the
page then asks for it) and `403 invalid_code` (wrong code, or the shared login lockout is active); these leave the link
usable.

## Messages

### `POST /api/v1/messages`

Send an SMS. **session or token** (scope `send`). Rate limit `SEND_RATE_PER_MIN` (default 60) **messages** per account per
minute: each recipient counts (a request to 20 numbers takes 20 of the 60; a request to more numbers than the limit takes the
whole minute's budget). A single-recipient send counts 1, as before. An MMS also counts each recipient against
`MMS_SEND_RATE_PER_HOUR`. `429 rate_limited` with `Retry-After`; nothing is queued then.

Headers: optional `Idempotency-Key` (1-128 chars; for several recipients the key is applied as `key#0`, `key#1`, ...).
Body:

```json
{"to": "+61412345678", "text": "hello", "device_id": "optional", "sim": 1}
```

`to` is a string or a list of up to 20 numbers; `text` 1-1600 chars; `device_id` defaults to the token's device, the
account default device, or (when no default is set) an active device; `sim` is a subscription id (default: the device's default SIM).

**"Connected" means status `active`** (the device list shows it as `online` or `stale`; `unreachable`, `unregistered`,
`blocked` and `revoked` are not connected). A send never goes to a phone that is not connected and **nothing is queued**
on a refusal. The chosen device is never silently replaced: if the explicit `device_id`, the token's device or the account
default device exists but is not connected, the answer is `409 device_not_connected`, even when another phone is
connected (pass that phone's `device_id` to use it, or change the default). With nothing chosen and no connected phone
at all (none paired, or every phone unreachable) the answer is `409 no_connected_device`; its `detail` says whether no phone
is paired or none is connected. `409 no_device` remains for a `device_id` that does not exist or belongs to another account.
An idempotent replay (same `Idempotency-Key`) still returns the earlier jobs, even if the phone has since gone away.
The connected check is repeated when the job rows are written, under the device row lock (a phone blocked, removed or
flagged `unregistered` between the check and the write gets `409 device_not_connected` and no job is left queued for it).
**A multi-recipient send is all or nothing:** every recipient is validated first and all jobs (with their MMS attachments) are
written in one transaction; on any refusal no job exists. `409 idempotency_conflict` (rare): a concurrent request with the same
`Idempotency-Key` was being written; retry with the same key.

`202 {"jobs": [{"id", "to_masked", "state": "queued"}]}` (`200` when everything was an idempotent replay).

Errors: `400` body not a JSON object; `403 token_device_restricted`; `409 no_connected_device` | `device_not_connected` | `no_device` | `idempotency_conflict` (see above);
`422` with `error` in `bad_number`, `empty_text`, `text_too_long`, `too_many_recipients`, `bad_sim`, `bad_idempotency_key`;
`503 push_unavailable` (Firebase not configured, see self-hosting).

Job states: `queued` -> `leased` (phone pulled it) -> `sent` -> `delivered`, or `failed`; `expired` (queued past
`JOB_TTL_S`; never leased, so final: no phone report changes it); `unknown` (lease ran out with no report; **never re-sent**, a late report from the phone corrects it).

**MMS**: with `"attachments": [staged ids]` (and optional `"subject"`) the job is an MMS; see [MMS](#mms-picture-messages).

### `GET /api/v1/messages/{job_id}`

Status of a send job. **session or token** (scope `read` or `send`).

`200 {"id","state","to_masked","device_id","sim_subscription_id","failure_reason","segments":{"total","sent","delivered","failed"},"created_ts","updated_ts"}`.
`404 not_found` for jobs of other accounts or outside a device-bound token's device.

### `DELETE /api/v1/messages/{entry_id}`

Task 55. Delete one entry of the merged stream from the gateway **only**: the copy in the phone's SMS app is not touched (Android
lets only the default SMS app delete, and this app is not one). **session** only (an API token gets `403 session_required`), CSRF
header required, rate limit 600 per minute per account. Body `{"confirm":"delete"}`, otherwise `422 confirmation_required`.
`entry_id` is a stored phone message's `id`, or a send job's `id` (= `job_id`). A job is only deletable in a terminal state
(`sent|delivered|failed|expired|unknown`); a `queued`/`leased` job answers `409 not_deletable`. Another account's id, an unknown id
or one already deleted: `404 not_found`. `200 {"ok":true}`. Audit entry `message.delete` (target type `message`/`job`, id, device id;
never text or number). The live event `message.deleted` follows (see Events).

*Tombstones.* The phone re-uploads its history, so a deleted message would come back. Deleting leaves a row in
`message_tombstones` that holds only a dedupe key and no content: for a phone message its `(device_id, device_msg_id)`; for a
deleted job the `device_msg_id` of the SENT-box upload that was matched to it, or, if that upload has not arrived yet, the
recipient blind index, a keyed hash of the body and the time (the next equal upload within 10 minutes claims the tombstone and
its key). `POST /api/v1/device/messages` skips tombstoned uploads (they are acknowledged in `acked` and counted in neither
`stored` nor `duplicates`). A stored duplicate of a deleted job's text is deleted with the job. Tombstones go with their device
(removing it) and with the account. MMS: a deleted entry's attachments and their bytes are removed in the same transaction (a blob
still shared by another recipient's copy stays); a deleted MMS job's tombstone also keeps the blind index of its MMSC Message-ID, so
the phone's Sent copy (`kind:"mms"`, same `mms_message_id`) is ignored, and an SMS upload never claims an MMS job's tombstone. The
SENT-box matching of SMS uploads to jobs only considers SMS jobs (an MMS job is matched by its Message-ID, never by its text).

### `PUT, DELETE /api/v1/messages/{entry_id}/star`

Task 56. Star ("save") or un-star one entry of the merged stream; `entry_id` is a stored message's `id` or a send job's `id`.
Both are idempotent. **session** only (a token gets `403 session_required`), CSRF header required, rate limit 120 per minute per
account. `200 {"ok":true,"starred":true|false}`; another account's id or an unknown id: `404 not_found`. Audit `message.star` /
`message.unstar` (ids only). Event `conversation.updated` with `{"reason":"starred","id","starred"}`. A star holds no content (table
`message_stars`: account, entry id, device id, time). Starred entries are **protected from bulk deletes**
(`POST /api/v1/conversations/delete`); deleting the single entry (`DELETE /api/v1/messages/{entry_id}`) removes its star with it.

### `POST /api/v1/conversations/read`

Task 56. Marks a conversation read. Read state is **server-side per account and conversation** (table `conversation_reads`: the
blind index of the normalised address and `read_up_to_ts`), so every browser and device of the account agrees. Body
`{"address":"+61412345678"}` (any form of the number, or a sender id); `400 bad_address` otherwise. The marker moves to now (or to the
newest inbound time if later) and never moves back. **session** only, CSRF required, 120 per minute per account.
`200 {"ok":true,"unread":0}`. Idempotent. The event `conversation.updated` `{"reason":"read"}` is sent only when something was unread.
The web app calls this when a conversation is opened (debounced) and for "Mark all read".

### `POST /api/v1/conversations/delete`

Task 56. Bulk delete from a conversation, from the **gateway and web app only**: the copy in the phone's SMS app is never touched.
Body `{"address", "scope":"all"|"older_than_days", "days": 7|30|90|180|365, "dry_run": bool, "confirm":"delete"}`.
`days` is required for `older_than_days` and must be one of the presets (7, 30, 90 = 3 months, 180 = 6 months, 365 = 1 year), else
`422 bad_days`; an unknown `scope` is `422 bad_scope`. "Older" is by the entry's time (`ts_ms`) against now minus `days`.
**session** only, CSRF required, 120 per minute per account (dry runs have their own bucket of 300 per minute). `confirm:"delete"` is required unless `dry_run` is true
(`422 confirmation_required`).

* Starred entries are **kept** (counted in `kept_starred`), and so are queued/leased jobs (`skipped_active`).
* `dry_run:true` changes nothing (no tombstones, audit or event) and answers with the counts a real call would produce at that moment.
* A real call deletes in one transaction and leaves the same tombstones as `DELETE /api/v1/messages/{entry_id}`, so the phone's
  re-uploads do not bring the messages back; a stored SENT-box duplicate of a deleted job goes with it. MMS entries are deleted
  like any other entry: their attachments and blobs go in the same transaction, and a starred MMS is kept with its attachments.
* `200 {"ok":true,"dry_run":bool,"deleted":N,"kept_starred":M,"skipped_active":K}`. Audit `conversation.delete` (target type
  `conversation`, a truncated blind key, scope, days and the counts; never text or numbers). Event `conversation.updated`
  `{"reason":"deleted"}`.
* Server-side hook for a later phone-side delete command: `MessageService.delete_conversation` and `MessageService.delete` both
  end in one function that learns the removed `(device_id, device_msg_id)` keys (`on_device_messages_deleted`). Nothing is sent to the
  phone today.

*Rulings (Task 56, web app context menus on the Conversations page).* (a) "Cannot delete in the app" means deleting never touches the
phone's own SMS copy: every delete confirm says "The copy on your phone is not deleted". (b) A starred ("saved") message is protected:
the bulk deletes skip it and report how many were kept; deleting one starred message needs the same confirm, which also says "This
message is starred". (c) Read state is server-side per account and conversation. The menus open on right-click, the ContextMenu key or
Shift+F10 on a focused row, a 500 ms touch long-press, or the visible "more" icon button of each conversation row and message bubble.

*UI note (Task 60, no API change).* On a mouse-like pointer (hover and fine pointer) a conversation row can also be dragged onto a trash
drop zone that slides in under the list while dragging; dropping opens the same "Delete all" confirm (dry-run counts, starred kept, the
phone's copy is not deleted) and never deletes by itself. The drag carries only the custom type `application/x-smsgw-conversation` with
an opaque key (no number, no text or URL). Escape or releasing elsewhere cancels. HTML5 drag and drop does not exist for keyboard or touch
users: they use the context menu, Shift+F10 / the ContextMenu key, the long-press or the "more" button. Every delete confirm (menu
choices, the bubble's trash, a drop) is a popover at the pointer or drop point (beside the focused element for the keyboard); at 600 px
wide or less it is a bottom sheet. Cancel has the focus first so a double click cannot confirm.

### `GET /api/v1/messages`

List stored messages (inbound and outbound) **and the account's send jobs**, oldest first. **session or token** (scope `read`).
Rate limit 600 per minute per account (`429 rate_limited` + `Retry-After`; the web app's live refreshes and polls stay far below).

Query: `conversation` (number or sender id), `device_id`, `after` (cursor), `limit` (1-200, default 50), `order` (`asc`, the
default, or `desc`; Task 54).
`200 {"messages": [{"id","device_id","direction":"in"|"out","address","body","sim_subscription_id","ts_ms","starred"}], "next_cursor": "..."|null}`.
`starred` (Task 56) is `true` for an entry the user starred (see `PUT /api/v1/messages/{entry_id}/star`); search results carry it too.
Pass `next_cursor` as `after` for the next page.
`order=desc` returns the same stream newest first, and `after` then means "older than this cursor": `?conversation=X&order=desc&limit=50`
is the latest 50 entries of a thread, and passing each `next_cursor` back as `after` walks back in time (a client reverses each
page to show it oldest first). Any other `order` is `400 bad_order`.

*Merged stream (Task 53).* Texts sent through the gateway (`POST /api/v1/messages`) appear as extra `direction:"out"` entries
that also carry `job_id` (equal to `id`), `state` (`queued|leased|sent|delivered|failed|expired|unknown`), `failure_reason`,
`segments_total|sent|delivered|failed` and `updated_ts` (seconds). `address` is the decrypted recipient, `body` the decrypted text,
and `ts_ms` is the job's `created_ts * 1000` (the time it was queued; it never moves when the state changes, so the position in the
thread and the cursor stay stable). Entries from the phone's uploads and from jobs are ordered together by `(ts_ms, id)`; one
`next_cursor` (a `(ts_ms, id)` keyset) works across both. `conversation` matches the normalised number, so `+61412345678` and
`0412345678` are the same thread. A device-bound token sees only the jobs of its device; other accounts' jobs are never visible.
Entries from the phone have no `job_id`/`state`; to refresh a job's state fetch `GET /api/v1/messages/{job_id}`.

*Duplicate rule.* The phone also uploads its SENT box, which contains the gateway's own texts. An uploaded `out` message is the
same text as a job when the device is the same, the recipient is the same (blind index of the normalised number), the bodies are
equal after decryption and the message time is within 10 minutes of the job's `created_ts`. The job is shown (it has the state);
the upload is not. Matching is one-to-one (each job absorbs at most one upload, nearest in time first): two identical texts sent
twice within the window need two jobs to be fully collapsed; a third identical text typed on the phone itself is shown. Done at
ingest (see `POST /api/v1/device/messages`) and, for rows stored before this rule existed, again at read time. Limit: a text that
the phone sent more than 10 minutes after it was queued is not matched and shows twice (the job entry plus the phone's copy).
Search (`/api/v1/search`) covers stored messages and the gateway's own jobs (see below). Errors: `400` (`bad_cursor`, non-integer `limit`, bad address),
`403 token_device_restricted` / `token lacks read scope`.

### `GET /api/v1/conversations`

**session or token** (scope `read`). Rate limit 600 per minute per account. `200 {"conversations": [{"address","last_ts_ms","count","unread"}], "truncated": bool}`
(newest first, at most 100). One entry per normalised address across received/uploaded messages **and send jobs** (a number you
have only sent to is listed): `last_ts_ms` is the maximum over both, `count` is the visible messages plus jobs (duplicate uploads
of gateway-sent texts, see `GET /api/v1/messages`, are not counted). Device-bound tokens count only their device.
`unread` (Task 56) is the number of **inbound** messages newer than the conversation's read marker (see
`POST /api/v1/conversations/read`) and newer than 30 days: older history, for example from a first sync, never counts as unread.
Outbound entries are never unread.

### `GET /api/v1/search`

**session or token** (scope `read`). Query `q` (1-200 chars; matches body or address, case-insensitive) over the last 90 days
of stored messages **and** gateway-sent jobs (at most 5000 rows scanned per source, 100 results, newest first; a
device-restricted token sees only its device). Rate limit 30 per minute per account (`429 rate_limited`). `200 {"results": [message...], "window_days": 90, "truncated": bool, "skipped": int}`.
A job appears as an outbound entry with the same extra fields as in [`GET /api/v1/messages`](#get-apiv1messages)
(`job_id`, `state`, segments, `failure_reason`, `updated_ts`); a phone SENT-box copy of a job is not listed twice.
`400` when `q` is missing or too long.

## Devices

A device view is `{"id","name","status","last_heartbeat_ts","battery","network","app_version","unrestricted_battery","default_sim","is_default","sims":[{"subscription_id","number","label","is_default"}],"alerts":[{"kind","ts"}]}`.
`alerts` (Task 74b) is empty unless another account tried to register this phone's number (or this phone):
`[{"kind":"number_conflict","ts":<unix seconds of the latest attempt>}]`. It names nobody; the Devices page shows it as one line
until the owner dismisses it ([`DELETE /api/v1/devices/{device_id}/alerts/{kind}`](#delete-apiv1devicesdevice_idalertskind)),
and removing the device clears it. A live `device.updated` carries it too.
`status` is `online` (heartbeat within 2x its interval), `stale`, `unreachable` (a probe went unanswered), `unregistered`
(FCM says the token is gone) or `revoked` (unpaired).

### `GET /api/v1/devices`

**session or token** (scope `read`). `200 {"devices": [view...]}` (only the bound device for a device-bound token).

### `POST /api/v1/devices/pair`

Issue a pairing QR. **session** only. Rate limit 10/min per account.
`200 {"token","code","payload_json","expires","qr_text","pairing_id","server_url"}`. `code` is the 8-character one-time code
(alphabet without `I L O 0 1`); `token` and `code` are both valid 15 minutes and single use (either one pairs).

* `qr_text` (Task 48) is what the web app encodes in the QR: exactly `<scheme>://<host[:port]>/pair#code=<CODE>`, built from
  `PUBLIC_URL` (scheme and host lower-cased, any path dropped), about 45 characters, so the QR stays small (error correction M,
  lowest version). The code is in the URL **fragment**, which browsers never send: no server or proxy log can hold it. The app
  reads host and code from it and fetches the public rest from [`GET /api/v1/device/bootstrap`](#get-apiv1devicebootstrap).
  `GET /pair` (not an API route) is a tiny public page (no login, `noindex`, strict CSP, no inline script) for a phone camera that
  opened the link: "Open the SMS Gateway app and scan this code, or enter this server address and code in the app". It never
  reads the fragment server-side.
* `payload_json` (kept for older clients) is the previous QR text:
  `{"v":1,"server_url","pk":"<server public key PEM>","token","expires","fcm":{"projectId","applicationId","apiKey","gcmSenderId"}?}`.
* `pairing_id` identifies this code in the live events ([`GET /api/v1/events`](#get-apiv1events): `device.paired`,
  `pairing.expired`). It is not a secret and cannot pair anything. `server_url` is `PUBLIC_URL` for the manual-entry display.

The phone then calls [`POST /api/v1/device/register`](#post-apiv1deviceregister).

### `GET /api/v1/pairing/{pairing_id}`

The status of one of your pairing codes (Task 50). The web pairing panel polls it every 3 s while its code is pending, in
addition to the live `device.paired` event, and shows success on whichever arrives first, so pairing success never depends on
the event stream getting through a proxy. **session** only (`401` otherwise; administrators `403`). Rate limit 120/min per
account. `Cache-Control: no-store`. Never contains the code or the token.

* `200 {"pairing_id","status":"pending","expires"}`: not used yet (`expires`: unix seconds).
* `200 {"pairing_id","status":"used","device_id","name","repaired"}`: a phone paired with it (`name` is the device's current
  name; `repaired`: an existing device re-paired). The outcome is stored on the pairing code in the registration's own
  transaction, so every worker process (and a restarted server) answers the same; a device that has since been removed
  leaves just `{"pairing_id","status":"used"}`.
* `200 {"pairing_id","status":"expired"}`: ran out unused.
* `404 {"error":"not found"}`: unknown id, or a code of another account.

### `PATCH /api/v1/devices/{device_id}`

**session or token** (scope `send`). Body any of `{"name": 1-150 chars, "default_sim": subscription_id|null, "default": bool}`
(`default` is refused for a device-bound token). `200` device view; `400 bad_request`; `404 not_found`.

### `DELETE /api/v1/devices/{device_id}`

Remove a device (Revoke / Delete on the Devices page are the same action). **session or token** (scope `send`).
Body `{"confirm":"remove"}` (or `?confirm=remove`): a **session** caller must send it, otherwise `422 confirmation_required`
(same pattern as contacts forget); an **API token** may omit it (older scripts keep working) but a wrong value is also
`422`. The server first rings a best-effort `unpair` doorbell (one attempt, 5 s timeout, no retries), then
**hard-deletes** the device row whatever its status (`active`, `revoked`, `blocked`, `unregistered`, ...), cascading its SIMs,
queued/leased jobs, messages, synced contacts, webhooks bound to it and API tokens bound to it; it also clears the account
default device. Only the audit entry `device.remove` (`phone_notified=true`, or `phone_notified=false reason=<reason>`) stays.
Push trouble never blocks the removal. `200 {"ok": true, "phone_notified": true|false, "reason"?: "fcm_unconfigured"|"push_failed"|"not_pushable"}`;
`404 not_found`. The phone's next signed call gets `401 device_unknown` (see [Device authentication errors](#device-authentication-errors)).

### `DELETE /api/v1/devices/{device_id}/alerts/{kind}`

Dismiss a device alert (Task 74b; `kind` is `number_conflict`). **session or token** (scope `send`; a device-bound token only
for its device). `200 {"ok":true,"cleared":true|false}` (`false`: it was already dismissed); `404 not_found` for an unknown
`kind` or a device of another account.

### `POST /api/v1/devices/{device_id}/probe`

Ask the phone to check in (FCM `ping`). **session or token** (scope `send`). `202 {"status":"probing"}`; if the phone does
not heartbeat within 60 s it becomes `unreachable` and a `device.offline` webhook fires. `409 device_not_pushable`,
`502 push_failed`, `503 push_unavailable`, `404 not_found`. Rate limit 10 per minute per device (`429 rate_limited`).

### `POST /api/v1/devices/{device_id}/resync`

Ask the phone to upload SMS it has not synced (FCM `sync`). **session or token** (scope `send`). `202 {"status":"ringing"}`;
errors as for probe (its own limit of 10 per minute per device). `202` only means FCM accepted the doorbell; the upload happens
later on the phone, and only if the app may read existing messages (Android `READ_SMS`). The Android app uploads **all** its texts
on the first Resync of a pairing (and whenever the server has nothing from it), afterwards from one day before
`GET /api/v1/device/sync-cursor` (see `docs/android.md`). Every ring is logged as `doorbell: device=<id> type=sync result=<status>`.

**Default device and default SIM (automatic).** The first device an account registers (no other device row exists, also true
after every device was deleted) becomes the account default device, and its default SIM is the first SIM it reports (the app
lists SIMs in slot order; a device that reports no SIMs gets its default SIM from the first heartbeat that carries
`sims`). Later devices never take the default; an owner who cleared the default keeps it cleared. When the default device is
removed and others remain, the oldest remaining `active` device (else the oldest remaining one) becomes the default and gets its
default SIM set if it had none. If a heartbeat's `sims` no longer contain a device's default SIM, the first reported SIM becomes
the default (audited `device.default_sim_changed`). All of this happens in one conditional write, so an account never has two
defaults and never has none while a promotable device exists. Re-pairing the same phone (`repaired`) follows the same rules.

### `PUT /api/v1/account/default-device`

**session or token** (scope `send`; refused for device-bound tokens). Body `{"device_id": "<id>"|null}`.
`200 {"default_device_id": ...}`; `400`; `404 not_found`.

## Live updates

### `GET /api/v1/events`

Server-Sent Events stream of changes for the signed-in user (Task 48). **session or token** (scope `read`; a device-bound
token only receives events of its device; a token without `read` gets `403`; an extension token receives only the contacts
events, see [Extension-token streams](#extension-token-streams)). Administrators get `403
admin_cannot_use_user_features` (there are no admin events). Anonymous: `401`.

Response `200`, `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-cache, no-store, no-transform`,
`X-Accel-Buffering: no`, no `Content-Length` (chunked). The first chunk (Task 50) is written at once and holds `retry: 3000`, a
~2 KB comment line (padding that pushes intermediaries with a small buffering threshold to pass the stream on), `: connected`
and a first `ping` event. Then frames `id: <epoch>-<n>` / `event: <name>` / `data: <JSON object>`, and, after `SSE_KEEPALIVE_S`
(default 10) seconds without one, a comment `: keepalive` together with `event: ping` / `data: {}`. Ids are monotonic within
one server process; `<epoch>` changes when the process restarts. `ping` carries no id (it never moves the resume point); it
exists because EventSource cannot see comments: the web app counts a stream that delivered nothing (not even a ping) for 30 s
as down, reconnects, and polls faster meanwhile. Clients should ignore `ping` otherwise.

| Event | Data | When |
|---|---|---|
| `device.paired` | `{"device_id","name","repaired","pairing_id"}` | a phone registered with one of this account's codes (`repaired`: an existing device re-paired) |
| `device.updated` | the device view (as in `GET /api/v1/devices`) | heartbeat, status change (unreachable, offline, unregistered, blocked, restored), rename, default SIM or default device change |
| `device.removed` | `{"device_id"}` | the device was removed |
| `pairing.expired` | `{"pairing_id"}` | an unused code of this process ran out |
| `contacts.synced` | `{"device_id","last_complete_ts","count"}` | a contacts snapshot completed (final page) |
| `contacts.changed` | `{"reason":"forgotten","device_id"?}` | (Task 61) contacts were forgotten (one device, or all: no `device_id`); pages that show contact names re-read them. No names or numbers |
| `message.new` | `{"device_id","message_ids":[...at most 50],"count"}` | the phone uploaded new messages: ONE event per upload batch, listing only the rows that were really stored (duplicates and echoes of gateway sends publish nothing) |
| `message.updated` | `{"id","reason":"parts"}` | the last part of a received MMS arrived (a stored message changed later; ids only). The Conversations page re-fetches the thread with the same refresh as `message.new` |
| `message.deleted` | `{"id","device_id","job_id"?}` | an entry was deleted from the gateway (`DELETE /api/v1/messages/{entry_id}`); `job_id` is present when it was a send job. Other tabs drop it from the thread and the list |
| `conversation.updated` | `{"reason":"read"}`, `{"reason":"deleted"}` or `{"reason":"starred","id","starred"}` | read state, a bulk delete or a star changed (no address in the event; the web app re-reads the list, and for `deleted` rebuilds the open thread) |
| `job.updated` | `{"job_id","device_id","state"}` | a send job was created or changed state (queued, leased, sent, delivered, failed, expired, unknown) |
| `resync` | `{}` | the server cannot replay what this client missed: reload everything shown (the Conversations page re-reads the list and rebuilds the open thread) |
| `ping` | `{}` | at the start and every `SSE_KEEPALIVE_S` while idle (health beat, no id) |

Events never contain message text, phone numbers, contact data, pairing codes or tokens, device credentials or push keys;
clients re-fetch through the normal API. **Resume:** send the last id as `Last-Event-ID` (EventSource does this on its own
reconnects) or as `?last_event_id=`: missed events are replayed from a 200-event buffer per account, or `resync` is sent when
they are gone (buffer overflow, a restart, a different process, or events that happened while no stream of the account was
open). **Limits:** `SSE_MAX_STREAMS_PER_ACCOUNT` (default 6), `SSE_MAX_STREAMS_PER_IP` (default 8, per client address; IPv6 per /64)
and `SSE_MAX_STREAMS` (default 16) open streams, of which the last `SSE_RESERVED_STREAMS` (default 4, at most a quarter of
`SSE_MAX_STREAMS`) are kept for accounts that have no stream open yet; beyond them
`429 {"error":"too_many_streams","scope":"account"|"ip"|"server"}` with `Retry-After: 30`. The stream ends when the account is no
longer active (blocked, disabled, deleted, made admin) or the token is revoked (checked every 15 s), after `SSE_MAX_STREAM_S`
(default 1800 s; `0` = never: the client reconnects and resumes, which frees the thread of a client a proxy never
disconnected), and on server shutdown. Every open and close is logged at INFO (`live stream opened: account=<first 8 chars>
ua=<browser family> resumed=yes|no ...`, `live stream closed: ... duration=<s> events=<n>
reason=client_disconnect|server_cap|account_blocked|token_revoked|shutdown`).
Events are in-process only (see *Live updates* in docs/self-hosting.md for proxies and multi-process deployments).

#### Extension-token streams

An [extension token](#extension-token-allow-list) may open this stream (the key proof is checked at connect like on any request,
over the request target as sent, including `?last_event_id=`; `EventSource` cannot send headers, so the extension reads it with
`fetch` and a `ReadableStream`). Such a stream receives **only** `contacts.synced` and `contacts.changed`: the filter is applied
by the server where the stream subscribes (replayed events) and where events are dispatched to it (live events), so no other
event type (`message.*`, `job.*`, `device.*`, `conversation.*`, `pairing.*`, or any type added later) ever reaches it, whatever is
published. Its framing differs in two ways so that nothing else appears on the wire: the greeting and the keepalive are comments
only (no `ping` event), and when a `resync` would be due it is sent as `contacts.changed` `{"reason":"resync"}` (re-read the
contacts conditionally with `If-None-Match`; only `{"reason":"forgotten"}` means the cached copy must be wiped). The same caps
(per account, per IP, server), the 15 s re-check (a revoked token or an inactive account ends the stream), `SSE_MAX_STREAM_S` and
the open/close log lines (`via=extension`) apply. Tests: `server/tests/oauth/test_extension_events.py`.

## Contacts

Synced phone contacts let the web compose field suggest recipients. They are **private user data** (third parties' names
and numbers): names, numbers and labels are encrypted at rest (AES-256-GCM, per-row data key, AAD = row id), numbers also
get a per-account blind index, nothing is logged, **administrators get `403 admin_cannot_use_user_features` on every
route below and no admin endpoint, page or audit entry contains a contact name or number** (the audit log records counts
only: `contacts.sync` `contacts=N removed=M`, `contacts.forget` `devices=D contacts=N`). Contacts are deleted when the
device is unpaired, removed or deleted, when the user is deleted, and by "Forget synced contacts". The browser keeps them
in page memory only. Uploading is opt-in on the phone (Settings -> Contacts); the server never asks a phone that did not
enable it, and a phone that did not grant READ_CONTACTS simply does not answer the `contacts` doorbell.

Since Task 58 contacts are **two-way**: the web app can add, edit and delete contacts, and the phone applies those changes to its
own address book (optional WRITE_CONTACTS permission). The list endpoint below is the merged book; the writes and the phone's
change protocol follow it. See [contacts.md](contacts.md) for the rules (what wins, what a snapshot does, expiry, failures).

**Snapshot semantics.** A phone uploads its whole address book as a numbered series of pages sharing a `sync_id`.
Each page upserts its contacts by `(device, id)` and marks them with that `sync_id`. Nothing is deleted until the page
with `final: true`, which, in the same transaction, deletes the device's contacts that are not marked with this `sync_id`
(people removed on the phone) and records `last_complete_ts` and `count`. An abandoned partial sync deletes nothing and its
rows are cleaned up by the next completed sync. A page with `seq: 0` and a new `sync_id` supersedes any unfinished sync;
a later page (`seq > 0`) of a `sync_id` that is no longer the device's current one gets `409 sync_superseded` (start over
with a new `sync_id`). Re-sending a page is harmless. Numbers are normalised with `DEFAULT_REGION`: valid ones are stored
as E.164, anything else keeps its digits and is flagged invalid (hidden from suggestions and from the default listing);
identical numbers on one contact are merged.

### `POST /api/v1/device/contacts`

**device** (an `active` device whose owner is `active`; `unregistered`, `blocked`, `revoked`, `disabled`, `pending` and
disabled owners get the generic `401 {"error":"device authentication failed"}`). Body
`{"sync_id": "<8..64 chars>", "seq": <int >= 0>, "final": <bool>, "contacts": [{"id": "<1..128 chars, the phone's contact id>",
"name": "<0..200 chars>", "numbers": [{"number": "<1..40 chars>", "label": "<0..40 chars>"}]}]}` (max 500 contacts per page, max 20
numbers per contact, body at most 1 MB, at most 20 000 contacts per device in one snapshot; control characters are refused).
The page is all-or-nothing. `200 {"ok": true, "stored": <contacts in this page>, "page_seq": <seq>}`.
Errors: `400 bad_request` (not a JSON object); `409 sync_superseded`; `413 payload_too_large`; `422` with
`bad_sync_id | bad_seq | bad_final | bad_contacts | bad_contact | bad_contact_id | bad_name | bad_numbers | bad_number |
too_many_numbers | too_many_contacts | contact_limit_exceeded` (`detail` is `contacts[i]` at most: offending content is never
echoed); `429 rate_limited` (12 new snapshots, i.e. `seq: 0` pages, per hour per device, plus a cap of 600 page requests per
hour; `Retry-After`). Audited once per completed snapshot as `contacts.sync` (counts only).

### `GET /api/v1/contacts`

The **merged contact book** (Task 58): every device's synced contacts plus the contacts created in the web app, with the web
edits and deletes already applied (an edited phone contact shows its edited version, a contact deleted in the web is absent).
**session or token** (scope `read`; a device-bound token sees only its device's contacts, another `device_id` is
`403 token_device_restricted`). Query: `device_id` (web-only contacts are left out then), `limit` (default 500, max 1000), `cursor`,
`include_invalid=1`, `q`. Rate limit 600 per minute per account.
`200 {"contacts": [{"id", "name", "numbers": [{"number": "+E164", "label"}], "source": "phone"|"web", "edited": <bool>,
"device_id": "<id>"|null, "notes": "<text>", "sync_state": "on_phone"|"pending"|"failed"|"web_only", "sync_reason": "<code>"|null}],
"synced": {"<device_id>": {"last_complete_ts": <ts|null>, "count": <n>}}, "next_cursor": "<opaque>"|null}`.
`source` is `phone` for a contact of a phone snapshot and `web` for one created in the web app; `edited` is true for a phone
contact whose web edit has not yet come back in a snapshot. `sync_state`: `on_phone` (the phone has it / confirmed the change),
`pending` (a change waits for the phone), `failed` (see `sync_reason`: `no_permission`, `expired`, `not_found`, ... the code the phone
sent), `web_only` (not written to any phone). `id` is an opaque server id. Only valid E.164 numbers are returned unless
`include_invalid=1` (then each number also has `"valid": bool`); contacts left without a number are omitted.
Pages are sorted by name (case- and accent-insensitive, then id); the cursor is a keyset on that order, so it never repeats a
contact and never skips one that still exists. Every response carries `Cache-Control: no-store` and an `ETag` (a hash of the
response body); `If-None-Match` with it gets `304` (also through an [extension token](#key-bound-tokens): the header is not
part of the signing string, the proof is still required). With `q` (max 100 chars) the server searches instead and returns at most 50
contacts (no cursor), best first: every query word a prefix of a name word, then the query inside the name, then the query's
digits inside a number (a leading national `0` is ignored); case- and accent-insensitive. `404 not_found` (a device that is
not yours), `400` (`bad_cursor`, bad `limit`, empty `q`).

### `POST /api/v1/contacts`

Create a contact in the web app. **session only** (+ CSRF; tokens get `401`), rate limited (300 writes per hour per account,
`429 rate_limited`). Body `{"name": "<1..200 chars>", "numbers": [{"number": "<any national or international form>",
"label": "<0..40 chars>"}], "notes": "<0..2000 chars>", "device_id": "<id>"|null}` (1..20 numbers, normalised to E.164 with the
server's default region; identical numbers are merged). `device_id` is the phone the contact is saved to: omitted = the account's
default device (when it is usable), `null` = web only; a device that is not yours or not connected is `422 device_not_available`.
With a device the server queues an `add` change for it and rings it (doorbell `contacts_apply`); the contact is shown at once with
`sync_state: "pending"`. `201 {"contact": {...as listed}, "warnings": [{"code": "duplicate_number", "number": "+E164",
"contact_ids": ["<id>"]}]}`: a number another contact already has is **allowed but warned about**. `422` `bad_name | bad_notes |
bad_numbers | bad_number | invalid_number | too_many_numbers | bad_device | device_not_available | contact_limit_exceeded` (5000 web
contacts per account; `detail` is `numbers[i]` at most, never the content). Audited as `contacts.create` (`numbers=N device=yes|no`).

### `PUT /api/v1/contacts/{contact_id}`

Replace a contact's name, numbers and notes (the same body as create without `device_id`; the target phone cannot change).
Works for web contacts and for phone-synced contacts (`id` from the listing); the edit is queued as an `update` change for the
contact's phone and shown at once (`edited: true` for a phone contact). The same answer and warnings as create, `200`.
`404 not_found` for an id that is not yours. Saving again after a `failed` change sends it again. Audited as `contacts.update`.

### `DELETE /api/v1/contacts/{contact_id}`

**session only.** Body `{"confirm":"delete"}` (or `?confirm=delete`), otherwise `422 confirmation_required`.
`200 {"ok": true, "id": "<id>", "also_on_phone": <bool>}`. A phone contact (or a web contact the phone already has) is queued as a
`delete` change: **it is removed from the phone's address book too**, and hidden in the web at once (it comes back with
`sync_state: "failed"` if the phone refuses). A web-only contact, or one the phone never saw, is simply removed.
`404 not_found`. Audited as `contacts.delete` (`on_phone=yes|no`).

### `GET /api/v1/device/contacts/changes`

**device** (signed like every device call; the signature covers the query string). The web edits waiting for this phone,
oldest first (`seq`). Query: `limit` (default and max 100), `cursor` (the `next_cursor` of the previous page). A change is
**offered again on every call until a result for it arrives** (so a lost response or a crash re-delivers it) and expires after 30
days (it then shows as `failed: expired` in the web). Changes for the same contact are offered one at a time, in order; a change
that needs the lookup key of a contact whose add is not confirmed yet is held back.
`200 {"changes": [{"id": "<change id>", "seq": <int>, "op": "add"|"update"|"delete", "key": "<the phone's lookup key>"|null,
"client_id": "<id>"|null, "created_ts": <ts>, "name": "<text>", "numbers": [{"number": "+E164", "label"}], "notes": "<text>"}],
"next_cursor": "<seq>"|null, "server_time": <ts>}`. `add`: `key` is null and `client_id` is the server's id for the new contact
(`name`, `numbers`, `notes` are the full contact to create); `update`: `key` is the phone's lookup key of the contact to replace
(`name`, `numbers`, `notes` are the new full values: set the name, replace the phone numbers, and the note); `delete`: `key` only,
no other fields. `Cache-Control: no-store`. Rate limited with the contacts page budget (600 requests per hour per device).
The Android permission needed is WRITE_CONTACTS; without it answer every change `rejected` / `no_permission`.

### `POST /api/v1/device/contacts/changes/result`

**device.** Body `{"results": [{"id": "<change id>", "state": "applied"|"failed"|"rejected", "new_lookup_key": "<1..128 chars>",
"reason": "<[a-z0-9_]{1,64}>"}]}` (1..100 results). `applied` for an `add` **must** carry `new_lookup_key` (the lookup key of the contact the
phone created, so the server can address it later and match it in the next snapshot); `failed` = the phone tried and could not
(`reason` e.g. `not_found`, `error`), `rejected` = it will not do it (`reason` `no_permission` when WRITE_CONTACTS was not granted: the
web shows "Allow contact editing in the app"). The first answer to a change closes it; the same answer again is accepted, a
different one is listed in `unknown`. `200 {"ok": true, "recorded": <n>, "unknown": ["<change id>"]}` (`unknown` also lists ids that do
not belong to this device). `422 bad_results | bad_result | bad_state | bad_reason | bad_lookup_key | new_lookup_key_required` (nothing
is recorded). The phone's **next completed snapshot is the truth**: applied changes are dropped from the server then. Audited as
`contacts.apply` (counts only).

### `POST /api/v1/devices/{device_id}/contacts/sync`

Ask the phone to upload its contacts (FCM doorbell type `contacts`). **session or token** (scope `send`). `202 {"status":"ringing"}`;
`409 device_not_pushable`, `502 push_failed`, `503 push_unavailable` (FCM not configured), `404 not_found`,
`429 rate_limited` (6 per hour per device). The phone uploads only if its owner enabled Contacts sync. The server also rings
this doorbell by itself when a phone's last completed sync is older than `CONTACTS_REFRESH_S` (default 6 h, `0` = off; at
most once per interval per phone, none while a ring is outstanding; a successful ring here counts as one; docs/contacts.md).

### `DELETE /api/v1/devices/{device_id}/contacts`

"Forget synced contacts" for one device (and the changes still queued for it). **session only** (+ CSRF; tokens get `401`). Body `{"confirm":"forget"}` (or
`?confirm=forget`), otherwise `422 confirmation_required`. `200 {"ok": true, "deleted": <n>}`; `404 not_found`.
Audited as `contacts.forget` (counts only).

### `DELETE /api/v1/contacts`

"Forget synced contacts" for all of the user's devices. Same rules as above. Also drops the changes still queued for the phones;
contacts created in the web stay (as web only). `200 {"ok": true, "deleted": <n>, "devices": <d>}`.

## Webhooks

Up to 20 per account. Delivery format and signature: [Webhook format](#webhook-format-and-verification).
A webhook view is `{"id","url","events":[...],"device_id","sim_number","template","enabled"}`.

### `POST /api/v1/webhooks`

**session or token** (scope `send`). Body:

```json
{"url": "https://hooks.example.com/x", "events": ["message.received", "message.delivered"],
 "device_id": null, "sim_number": null, "template": null, "enabled": true}
```

`events` is a non-empty subset of `message.received`, `message.sent`, `message.delivered`, `message.failed`,
`device.offline`. `device_id` / `sim_number` narrow which device or SIM number it fires for. `template` is an optional JSON
string with `{{from}} {{to}} {{text}} {{device}} {{event}} {{sim}}` placeholders (substituted into string values only).
`https` is required and private/loopback targets are refused unless `ALLOW_PRIVATE_WEBHOOKS=true`.
`201` webhook view plus `"secret": "whsec_..."` (**shown only here**). Errors: `409 too_many_webhooks`;
`422` `bad_url`, `bad_events`, `bad_template`, `bad_device`, `bad_sim_number`, `bad_enabled`; `403 token_device_restricted`.

### `GET /api/v1/webhooks`

**session or token** (scope `read`). `200 {"webhooks": [view...]}`.

### `PATCH /api/v1/webhooks/{webhook_id}`

**session or token** (scope `send`). Any of `url, events, template, enabled, device_id, sim_number`. `200` view; `404 not_found`;
`422` as for create. The secret cannot be changed or re-read: delete and recreate to rotate it.

### `DELETE /api/v1/webhooks/{webhook_id}`

**session or token** (scope `send`). `200 {"ok": true}`; `404 not_found`.

### `GET /api/v1/webhooks/{webhook_id}/deliveries`

**session or token** (scope `read`). Query `limit` (1-200, default 50). `200 {"deliveries": [{"id","event","status":"pending"|"delivered"|"failed","attempt","response_status","response_prefix","next_attempt_ts","created_ts"}]}`.
Deliveries are pruned after 14 days / 200 per webhook.

### `POST /api/v1/webhooks/{webhook_id}/test`

Queue a `webhook.test` delivery. **session or token** (scope `send`). `202 {"delivery_id"}`; sent by the scheduler within about 15 s.
Rate limit 10 per minute per account (`429 rate_limited`).

## API tokens

Tokens are for scripts and integrations. Scopes: `send`, `read`. A token may be bound to one device. Every token has a `kind`:
`api` (created here, unrestricted within its scopes) or `extension` (created only by the browser extension's
[OAuth sign-in, approved on the phone](#extension-oauth): key-bound and limited to the [extension allow-list](#extension-token-allow-list)). The web
page (Account > API tokens) has two tabs, **API tokens** and **Extension tokens** (revoke only, "Tied to a browser" badge);
revoked tokens are not listed there.

### `POST /api/v1/tokens`

**session** only. Body `{"label": "<=100 chars", "scopes": ["send","read"], "device_id": null}`. Always mints `kind` `api`
(`"kind"` other than `"api"` in the body is `422 bad_kind`).
`201 {"id","label","scopes","device_id","revoked","created_ts","kind":"api","bound":false,"token":"smsgw_..."}`; the token is
**shown only here**. `422 bad_label | bad_request | invalid | bad_kind` (unknown scope, device not yours).

### `GET /api/v1/tokens`

**session** only. Optional `?kind=api|extension` (anything else `422 bad_kind`).
`200 {"tokens": [{id,label,scopes,device_id,revoked,created_ts,kind,bound,key_thumbprint?}]}`. `bound` is true for a key-bound
(extension) token, which also carries `key_thumbprint` (base64url SHA-256 of its public key; the page shows the first 8
characters). The public key itself is never returned.

### `DELETE /api/v1/tokens/{token_id}`

**session** only. `200 {"ok": true}`; `404 not_found`.

## Account security

Local (password) accounts only (except `sessions/revoke`, `profile` and [Google accounts](#google-accounts)); Google-only accounts get `404 not_applicable`. All **session**,
rate limit 30/min per account.
Re-authenticating calls need `{"password", "code"}` or `{"password", "recovery_code"}` and share the login lockout (wrong
answers return `403 {"error":"invalid_credentials"}`).

### `GET /api/v1/account/security`

`200` TOTP status (`totp_enabled`, recovery codes remaining, ...).

### `POST /api/v1/account/totp/begin`

Starts enrolment. `200 {"secret","otpauth_uri"}` (nothing is active until confirmed); `409 already_enabled`.

### `POST /api/v1/account/totp/confirm`

Body `{"code"}` (the 6-digit code from the new authenticator proves the device). With no verified email address, or no outgoing
mail, it activates at once: `200 {"recovery_codes": [...]}` (**shown once**). With a verified address and working mail the
enrolment waits for approval (kind `own_tfon`, 8 hours, single use, `/approve/<token>`): nothing is activated, the pending
enrolment secret is kept and the answer is `202 {"pending": true, "email": "j***@example.com", "expires_in": 28800}`; the recovery
codes come with the approval. `422 invalid_code`; `409 no_pending_enrolment | enrolment_changed`; `502 email_not_sent`; `429`.

### `POST /api/v1/account/totp/disable`

With a verified address and working mail: no body needed, `202` pending as above (kind `own_tfof`; `409 not_enabled`). Otherwise
body: password plus code or recovery code, `200 {"ok": true}`; `403 invalid_credentials`; `409 not_enabled`.

### `POST /api/v1/account/totp/recovery-codes`

Regenerate recovery codes (old ones stop working). Body: password plus code or recovery code (always). `200 {"recovery_codes": [...]}`;
`409 conflict`.

### `POST /api/v1/account/password`

Change the own password. Body `{"new_password","confirm_password"?}` (8-1024 characters; `confirm_password` must equal it, else
`422 password_mismatch`; `422 invalid_password` with `detail`). With a verified address and working mail no current password is
needed: the new password **hash** (never the plaintext) is parked in a single-use `own_pw` token (8 hours; a newer request replaces
it), a link `/approve/<token>` is mailed and the answer is `202 {"pending": true, "email": "j***@example.com", "expires_in": 28800}`;
approving signs out the other browsers (kind `own_pw` also dies when the password or the session epoch changed meanwhile).
Otherwise body also `{"current_password","code"?|"recovery_code"?}` (a code is required when TOTP is on; shares the login lockout)
and it applies at once: `200 {"ok":true}`, every **other** browser session of the account is signed out (this one stays); audit
`account.password.change` (`via=web`); `403 invalid_credentials`. `502 email_not_sent`; `429` (10 requests per hour per account).

### `POST /api/v1/account/password/remove`

Back to Google sign-in only: removes the local password AND two-factor authentication. Needs a linked Google account
(`409 no_google_link`) and is refused for administrators (`403 admin_keeps_password`). With a verified address and working mail: no
body needed, `202` pending as above (kind `own_pwrm`). Otherwise body `{"current_password","code"?|"recovery_code"?}` and `200 {"ok":true}`.

### `PUT /api/v1/account/profile`

The own display name and/or username. **Any** signed-in account (local, Google-only or administrator), session + CSRF, 10 per
5 minutes per account. Body `{"display_name"?, "username"?, "password"?, "code"?|"recovery_code"?}`. `display_name`: optional
plain text, 1-100 characters after trimming, no control, line-separator or bidirectional-override characters; `null` or `""`
removes it. `username`: the signup rule (trimmed, 1-150 characters, not starting with `firebase:`). The same value is no change.
With a verified address and working mail neither a password nor a code is needed: a changed name becomes ONE proposal (kind
`own_prof`) and the answer is `202 {"pending":true,"email","expires_in":28800,"changed":[field names]}`; the approval page shows old
and new. Otherwise a rename needs the current `password` when the account has one, plus a code when two-factor is on (the login
lockout is shared), a Google-only account renames with its session alone, and it applies at once: `200 {"ok":true,"changed":[field
names],"username","display_name"}`; audit `account.profile.update` (`fields=...`, never the values); a rename sends a security email
to the verified address. `400 nothing_to_change`; `422 invalid` (with `detail`); `403 invalid_credentials`; `409 username_taken`.

### `POST /api/v1/account/sessions/revoke`

"Sign out other sessions": every other browser session of the account stops working at once; the calling one stays. Any
account kind (local or Google-linked), empty body. API tokens are not sessions: revoke them under API tokens. `200 {"ok":true}`;
audit `account.sessions.revoke`.

### `GET /api/v1/account/email`

`200 {"email","email_verified","can_verify": <SMTP configured>}`.

### Google accounts

The Google accounts the signed-in account can sign in with (any account: local, Google-only or administrator). All
**session** with CSRF, rate limit 30/min per account.

### `GET /api/v1/account/google`

`200 {"links":[{id,email,via,linked_ts,last_used_ts}],"limit":5,"enabled":<Google sign-in offered>,"required":<google_required>}`,
oldest first. `email` is the verified Google email at link time (`null` when none was recorded); `via` is `invitation`, `signup` or
`profile`; `last_used_ts` is `null` until the first sign-in with it.

### `POST /api/v1/account/google`

Links another Google account. Body `{"id_token":"<Firebase ID token>"}` from the same popup as the login page (the
security page sends the browser to `/login?link=google`, where the Firebase sign-in runs). Verified like a login (audience = the
current project id) and needs `email_verified: true`. `201 {id,email,via:"profile",linked_ts,last_used_ts:null}`; audit
`google.linked` (`via=profile`, never the email) and a security email to the verified account address.
`404 google_disabled` (Google sign-in not enabled and configured); `400 invalid_id_token`; `403 google_email_unverified`;
`409 google_already_linked` (the Google account is linked to this or ANOTHER account: one code, no account disclosed);
`409 google_link_limit` (`"limit": 5`).

### `DELETE /api/v1/account/google/{link_id}`

De-links one of the account's Google accounts. With a verified address and working mail it waits for the emailed link (kind
`own_gunl`): `202 {"pending":true,"email","expires_in":28800}`, still linked until approved. Otherwise `200 {"ok":true}`; audit
`google.unlinked` and a security email.
`404 not_found` (unknown, or another account's); `409 needs_credentials` (its last link while the account has a password but no email
address); `409 last_sign_in_method` when it would leave the account without a way in: its
last link while it has no password, or, while Google sign-in is required, the last link of a non-administrator.

### `POST /api/v1/account/email`

Change or add the email. Body `{"new_email"}`; with no verified current address (or no mail) also `"password"` and, when TOTP is on,
`"code"`/`"recovery_code"`. `202 {"ok":true,"pending":true,"email":"n***@example.com","expires_in":28800,"message":...}` regardless
of whether the address is already used (`email` is the typed address, masked); a verification link is mailed to the NEW address
(valid 8 hours) and nothing changes until it is opened. `409 smtp_not_configured`; `403 invalid_credentials`; `422 invalid`. 5/hour per account.

### Own changes approved by the emailed link

Public (no session, no CSRF: the emailed link is the proof), rate-limited 30/min per client; the token goes in the JSON body, never in
a URL. `GET /approve/<token>` is a page that changes nothing (a mail scanner opening it consumes nothing). Both calls answer
`400 invalid_or_expired` for an unknown, used, expired (8 hours), replaced or declined link, or one whose account moved since (status,
verified address, password hash; for password changes also the session epoch).

#### `POST /api/v1/account/approve/info`

- `POST /api/v1/account/approve/info` `{"token"}`: read-only. `{"action","summary","username","expires_ts","fields":[{field,from,to}]`
  (profile, password) `| "google"` (unlink)`, "problem":{error,detail}` when the change is no longer possible (it can only be declined)`}`.
  `action` is `profile | password | totp_on | totp_off | pw_remove | google_unlink`.
#### `POST /api/v1/account/approve`

- `POST /api/v1/account/approve` `{"token","decision":"approve"|"decline"}`: approve re-checks the change (`409 username_taken |
  not_enabled | already_enabled | enrolment_changed | last_sign_in_method | needs_credentials | no_google_link`, nothing consumed on
  failure) and applies it; decline drops it. `200 {"ok":true,"decision","action"[,"recovery_codes":[...] (totp_on, shown once)]
  [,"signed_out":true]}`. Credential changes sign out every other browser (a browser signed in to that very account stays signed in).
  Audit `account.<action>.requested | approved | declined` (`via=email_link`; field names only, never values or the password hash).

## Admin

All **session** with the `admin` role (`401` without a session, `403 {"error":"admin only"}` otherwise).

### `GET /api/v1/admin/accounts`

Query `status` (`pending` or any status). `200 {"accounts": [{id,username,role,status,created_ts}]}`.

### `POST /api/v1/admin/accounts/{account_id}/approve`

`200 {"ok": true}`; `404`; `409 invalid_state` (invited accounts are activated by their invitation); `409 cannot_modify_self`.
Same guards and audit as block/unblock below (kept at this path for older clients).

### `POST /api/v1/admin/accounts/{account_id}/reject`

Never-active accounts become `rejected`; active ones become `disabled` (their data is kept). `200 {"ok": true}`; `404`;
`409 cannot_modify_self | last_admin | invalid_state` (an administrator can never reject or disable their own account; the
last active administrator is protected even against concurrent requests; invited account: revoke the invitation instead).
Audit-logged (`user.reject`).

Refused destructive attempts on users and devices (`block`, `unblock`, `approve`, `reject`, `delete`, device `block`/`remove`)
are audit-logged as `<action>.denied` with `reason=<error code>` (never the typed confirmation). `user.delete` records
`username=<name>`; successful user changes are written in the same transaction as the change. Deleting a user also drops their
queued outgoing emails.

### `GET /api/v1/admin/overview`

`200 {"users":{local,cloud,pending,blocked,invited},"devices":{online,stale,unreachable,blocked,other},"queued_jobs",
"services":{"fcm","firebase_auth","smtp"}}` (booleans: configured yes/no; no secrets).

### `GET /api/v1/admin/setup-status`

What still has to be set up, from real server state (no secrets): `200 {"items":[{"id","title","kind":"required"|"optional"|"info",
"state":"complete"|"todo","detail","href"}]}`. Items, in order: `admin` (kind `info`: always complete, only an administrator can read this), `push` (required;
complete only when a service-account key is stored and accepted, or comes from the `FCM_SERVICE_ACCOUNT` file, AND all four client
options are saved; `detail` names what is missing), `email` (required; SMTP configured through the environment or the admin page),
`authentication` (optional; complete only when Google sign-in via Firebase is switched on, configured AND the Firebase script bundle is vendored on this server; otherwise `todo` with the detail "Firebase script bundle is not vendored on this server (run server/tools/vendor_firebase.sh)"), `local-signin` (kind `info`, always
complete). Informational (`info`) items are shown but never counted: the hub summary counts only `required` items ("0 of 2 required steps complete" on a fresh server). `href` points into the setup wizard step that still needs attention: `push` is `/admin/fcm#step-1` (client options missing), `#step-2` (key missing or unusable) or `#step-3` (both saved: verify), `authentication` is `/admin/auth#step-4`, `local-signin` is `/admin/auth#step-1`. When a key is stored but unusable, the `push` detail carries the real reason (e.g. "could not be decrypted") instead of "Missing: the service-account key". The audit log is not a setup item. Drives the status cards on `/admin/settings`, the settings tabs and
the Users page chips.

### `GET /api/v1/admin/users`

All accounts, local and cloud (Google) together. Query `type=local|cloud`, `status=` (e.g. `pending`, `invited`,
`disabled` = blocked), `q=` (substring of username, email or display name), `page`, `page_size` (max 200, default 50).
`200 {"users":[{id,username,display_name,email,email_verified,role,status,created_ts,totp_enabled,type,device_count,last_seen_ts}],
"total","page","page_size","smtp_configured"}`; each user also carries `google_linked` (bool) and `google_links` (count).
`type` is `cloud` when the account has a Google link. `400 bad_type`.

### `GET /api/v1/admin/users/{account_id}`

`200 {"user": {...as listed}, "devices":[{id,name,status,last_heartbeat_ts,app_version,battery,sim_count,created_ts}],
"google_accounts":[{id,email,via,linked_ts,last_used_ts}]}` (no SIM numbers). `404`.

### `POST /api/v1/admin/users/{account_id}/block`

Reversible: status `disabled`. Sessions, API tokens, devices, webhooks and queued jobs of that user stop at once.
`200 {"ok":true}`; `404`; `409 cannot_modify_self | last_admin | invalid_state` (only active accounts). Audit-logged.

### `POST /api/v1/admin/users/{account_id}/unblock`

`200`; `404`; `409 invalid_state | cannot_modify_self`. Audit-logged.

### `DELETE /api/v1/admin/users/{account_id}`

Hard delete with cascade (devices, messages, jobs, webhooks, tokens). Body `{"confirm":"<username or email>"}`.
`200`; `404`; `409 cannot_modify_self | last_admin`; `422 confirmation_required`. Audit-logged.

### Editing another account

An administrator can edit ANY other account, other administrators included, with the routes below; never their own account
(`400 cannot_modify_self`: that is the "Your account" dialog). Owner ruling 2026-12-27: an administrator's change is applied **at once** with **no confirmation by email** (only a user's own changes wait for an emailed link). Admin session + CSRF, 30/min per
administrator; `404 not_found` for unknown ids. Success is audit-logged with field names only (never names, addresses or
passwords), refusals as `user.<name>.denied` with `reason=<error code>`. The account's verified address gets a security email.
Administrators still never see messages, contacts, API keys, webhook targets or SIM numbers.

### `PUT /api/v1/admin/users/{account_id}/profile`

Body: any of `{"display_name","username","email"}` (rules as for [`PUT /api/v1/account/profile`](#put-apiv1accountprofile)).
The display name and username change at once. A **different** `email` is not written: like the account's own email change, a
verification link goes to the NEW address (one pending change per account: a newer request voids the older link), and the current
address and its verified state stay until the link is opened (the old address is told then). An email cannot be removed here.
`200 {"ok":true,"changed":[...],"email_pending":<bool>,"pending_email":"al***@example.com"|null}`; audit
`admin.user.profile_update` (`fields=display_name,username,email;email=pending`); the email link lives 24 hours. `400 nothing_to_change`; `422 invalid`;
`409 username_taken | email_taken` (no account named) `| smtp_not_configured` (a new email needs outgoing email: nothing changes)
`| invalid_state` (only an active account changes its email).

### `POST /api/v1/admin/users/{account_id}/password`

Body `{"new_password","confirm_password"}` (8-1024 characters). Sets a new local password, clears the login lockout and signs
out every browser of the account. A Google-only account may be given one as a local fallback, except a non-administrator while
Google sign-in is required. `200 {"ok":true}`; audit `admin.user.password_set`. **No email is sent**: tell the person the password yourself. `422 password_mismatch | invalid_password`;
`409 invalid_state` (invited: the invitation link sets it) `| no_local_password`.

### `DELETE /api/v1/admin/users/{account_id}/totp`

Turns the account's two-factor authentication off (recovery codes too) and signs out every browser of the account.
`200 {"ok":true}`; audit `admin.user.totp_reset`; `409 not_enabled`.

### `GET /api/v1/admin/users/{account_id}/google`

`200 {"links":[{id,email,via,linked_ts,last_used_ts}],"limit":5,"required":<google_required>}` (the Google email is shown to
administrators).

### `DELETE /api/v1/admin/users/{account_id}/google/{link_id}`

Unlinks one of that account's Google accounts. `200 {"ok":true}`; audit `admin.user.google_unlink`. `404 not_found` (unknown, or
another account's link); `409 needs_credentials` (its last link while it has a password but no email address) `| last_sign_in_method` under exactly the rule of the account's own de-link (never its last way in,
administrators included).

### `POST /api/v1/admin/devices/{device_id}/block`

Reversible device status `blocked`: the phone is refused (401), queued jobs fail with `device_blocked`, no doorbell or
probe is sent. The change is a compare-and-swap from any status except `blocked`/`revoked`, with the job failures in the
same transaction: a removal, another block or a heartbeat that races it is never overwritten (`409 invalid_state` when the
device turned `blocked`/`revoked` meanwhile). `200`; `404`; `409 invalid_state`. Audit-logged.

### `POST /api/v1/admin/devices/{device_id}/unblock`

Restores access: `blocked` -> `active` as a compare-and-swap (`409 invalid_state` when it is no longer `blocked`, e.g. the
owner removed it meanwhile). The device is `active` at once (shown `online`/`stale` from its last heartbeat until the
next one); it does not go through `unreachable`. A device that was `unregistered` when it was blocked comes back `active`
with its old FCM token; the first doorbell FCM answers `UNREGISTERED` flags it `unregistered` again and the phone repairs
itself with `PUT /api/v1/device/fcm-token`. Failed jobs stay failed. `200`; `404`; `409 invalid_state`. Audit-logged.

### `DELETE /api/v1/admin/devices/{device_id}`

Revokes and deletes the device with its jobs/messages/SIMs. Body `{"confirm":"<device name>"}`. `200`; `404`;
`422 confirmation_required`. Audit-logged.

### `GET /api/v1/admin/auth`

`200 {"firebase_enabled","firebase_configured","project_id","web_config":{apiKey,authDomain,appId,projectId,messagingSenderId?}|null,
"local_login_enabled": true,"signup_enabled","signup_requires_approval","phone_signin_enabled","google_required","phone_signin_ready",
"phone_signin_counts":{"users_with_email","users_with_mobile_field","users_with_sim_number","users_with_approving_phone"}}`.
`phone_signin_ready` = push messaging (FCM) is configured; the counts are numbers only (never who). `google_required` is
the effective value: on only while Google sign-in is also enabled and configured.

### `PUT /api/v1/admin/auth`

Any of `firebase_enabled`, `project_id`, `web_config`, `signup_enabled`, `signup_requires_approval`, `phone_signin_enabled`
(applied immediately, env values are only the defaults; `PHONE_SIGNIN_ENABLED` defaults to false). Turning phone sign-in on
without FCM is `422 push_not_configured`. `web_config.projectId` must equal `project_id`; enabling needs both. Local
username/password sign-in cannot be turned off: `{"local_login_enabled": false}` is `422 local_login_cannot_be_disabled`.
`google_required` (default false): every account that is not an administrator and has a Google link signs in with Google only (local
password sign-in answers `403 google_required` after a correct password); local signup is refused and user invitations are accepted
with Google; the
password sign-in stays for accounts that have not linked a Google account yet (they are asked to on Account security). The
password-only page `/admin/login` is always there for administrators (and anyone, under these same rules). Administrators, phone
sign-in and API tokens are unaffected. It can be turned on only while Google sign-in is enabled, configured and its SDK vendored
(`422 google_not_ready`), and while it is on Google sign-in cannot be switched off or its setup removed (`422 google_required_on`).
`200` as GET; `422 invalid | invalid_project_id | invalid_web_config | project_mismatch | firebase_not_configured | google_not_ready |
google_required_on | nothing_to_update`.
Audit-logged (field names only).

### `GET /api/v1/admin/audit`

Latest administrator actions, newest first. Query `limit` (max 200), `action`, `actor` (account id), `target_type`.
`200 {"entries":[{id,ts,actor_id,action,target_type,target_id,detail}]}`. Entries never hold secrets, setting values or content.

### `POST /api/v1/admin/users`

Invite a user. Body `{"username","email","role":"user"|"admin"}`. Rate limit 30/hour per admin.
`201 {"id","emailed": bool, "invite_link"?}`; `invite_link` appears only when no email could be sent (copy it to the user;
it is never stored). `422 invalid`; `409 email_taken | username taken`.

### `POST /api/v1/admin/users/{account_id}/resend-invite`

For not-yet-accepted invitations only; earlier links stop working. `200` as for create; `404`; `409 not_invited`.

### `DELETE /api/v1/admin/users/{account_id}/invite`

Revoke (deletes the still-`invited` account). `200 {"ok": true}`; `404`; `409 not_invited`.

### `POST /api/v1/admin/users/{account_id}/disable-totp`

Remove a user's two-factor authentication (lost authenticator). `200 {"ok":true,"was_enabled":bool}`; `404`. Audit-logged.

### `GET /api/v1/admin/email`

Effective outgoing-email settings (password never returned). `200` description object.

### `PUT /api/v1/admin/email`

Body `{"host","port"?,"security":"starttls"|"ssl"|"none","user"?,"password"?,"from"}`. These settings override the `SMTP_*`
environment as a whole; omit `password` to keep the current one, send `""` to clear it. `200` description; `422 invalid`
(including credentials without TLS to a non-local host unless `SMTP_ALLOW_INSECURE_AUTH=true`).

### `DELETE /api/v1/admin/email`

Remove the override and fall back to the environment. `200` description.

### `POST /api/v1/admin/email/test`

Body `{"to"}`. Sends synchronously. Rate limit 5 per 10 minutes. `200 {"ok":true}`; `409 smtp_not_configured`;
`502 {"error":"smtp_failed","detail":"<exception type>"}`; `422 invalid`.

### `GET /api/v1/admin/fcm`

Push (Firebase) status: `200 {"configured" (a usable client can be built),"stored" (a key is stored in settings, whether or not it is usable),"stored_unusable" (stored but no client can be built from it, e.g. the master key changed or the data is damaged),"stored_error" (a short secret-free reason, or null; set whenever a stored or file-sourced key is unusable),"source":"db"|"file"|null (`db` as soon as a key is stored, even if unusable),"project_id","service_account_project_id" (the service account's `project_id`, same value; the UI warns when it differs from `client_options.projectId`),"stored_ts":<unix seconds the stored key was saved>|null,"client_options":{projectId,applicationId,apiKey,gcmSenderId}|null,"last_check":{"ok","ts","error"?}|null}`.
`last_check` is the result of the latest validation (a successful `PUT` of a key or `reinit` gives `{"ok":true,"ts"}`, a failed `reinit` gives `{"ok":false,"ts","error"}`; `null` when unknown, after a reset or a server restart). `source` is `db` for a key stored through the UI/API and `file` when it comes from the `FCM_SERVICE_ACCOUNT` file (no `stored_ts`). A stored-but-unusable key is a normal, recoverable state: the UI shows the error and offers *Reset service-account key* and *Re-initialise*; `PUT` stays `409 already_configured` until it is reset. The key, client email and key id are never returned.

### `PUT /api/v1/admin/fcm`

Body `{"service_account": <JSON object or JSON string>, "client_options": {projectId, applicationId, apiKey, gcmSenderId}}`
(either or both). Rate limit 10 per minute per administrator (`429`). Saved values are never replaced in place:
`409 already_configured` (`detail` says "Reset it first") when `service_account` is sent while a service account is stored in
settings, or when `client_options` is sent while all four values are already saved (nothing is stored, Google is not contacted;
a file-configured key is not "stored in settings"). `409 file_sourced` when `service_account` is sent while the key comes from the `FCM_SERVICE_ACCOUNT` file ("change the file/env and restart"; nothing is stored, so a key saved here can never shadow the file). Saving client options is a compare-and-set on the value read during the check: a concurrent save by another administrator also gives `409 already_configured` and is never overwritten. In a combined `PUT` (`service_account` and `client_options`) that loses the client-options race, the key has already been validated and stored: the `409` `detail` then says "The service account key WAS saved", and the key save is audited (`settings.fcm.update`, `fields=service_account`) like any other. To change a value, Reset it and add it again. Fewer than four saved client options may still be completed. The service account is validated by minting a token, then stored encrypted. `200` status;
`422 invalid_service_account | wrong_file_google_services | wrong_file_oauth_client | invalid_client_options | nothing_to_update`. Validation contacts Google with a 15 s bound (each HTTP call to Google also has a 10 s timeout):
`504 network_timeout` (nothing stored) or `502 network_error` when Google cannot be reached; `detail` is a readable message with no secrets.

Wrong-file detection (checked before anything else, nothing stored, no file content echoed): a JSON with `project_info` and
`client` is `google-services.json` and gets `422 wrong_file_google_services`; a JSON with an `installed` or `web` key (OAuth client
secret) gets `422 wrong_file_oauth_client`. Both `detail`s explain where the service-account key comes from (Project settings,
Service accounts, Generate new private key). Any other JSON lacking `type`, `project_id`, `private_key` or `client_email` gets
`422 invalid_service_account` with the missing field names plus a plain-words description of what a service-account key contains.

### `POST /api/v1/admin/fcm/reinit`

Re-run validation against the key already in use (stored or file-configured): drops the cached client and mints a fresh
token, bounded to 15 s. Rate limit 10 per minute. `200 {"ok":true,"project_id","checked_ts"}`;
`422 {"ok":false,"error":"not_configured"|"invalid_service_account","detail"}`; `502 network_error`; `504 network_timeout`.
Audit action `settings.fcm.reinit` (no values).

### `DELETE /api/v1/admin/fcm`

Reset the stored service account (the client options are not touched). Requires confirmation: body `{"confirm":"reset"}` or query
`?confirm=reset`, otherwise `422 confirmation_required` and nothing is deleted. `409 file_sourced` (no audit entry, nothing
changed) when the key comes from the `FCM_SERVICE_ACCOUNT` file and none is stored: there is nothing to reset. `200` status
(`source: "file"` if a key is stored AND `FCM_SERVICE_ACCOUNT` points at a file, which Reset never touches). Audit action `settings.fcm.reset` (no values).
Sending messages returns `503 push_unavailable` until a key is added again.

### `DELETE /api/v1/admin/fcm/client-options`

Reset the saved client options (the four public values from `google-services.json`; the service account is not touched).
Same confirmation rule (`{"confirm":"reset"}` or `?confirm=reset`, else `422 confirmation_required`). `200` status. Audit action
`settings.fcm.client_options.reset` (no values). New pairing QR codes then carry no `fcm` block until the options are saved again.

## Phone sign-in

Phone-approved sign-in with number matching for **user** accounts (administrators keep password + two-factor). Design:
`docs/superpowers/specs/2026-12-25-phone-auth-design.md`. It is offered only while the administrator switched it on
(`phone_signin_enabled`, Settings > Authentication, step 6) **and** push messaging (FCM) is configured; otherwise every
public route below answers `404 {"error":"phone_signin_disabled"}` (the status/complete routes `404`), and the device routes
answer an empty list / `404`. Local username/password and Google sign-in are unchanged. Every endpoint is
`Cache-Control: no-store`. Test vectors and sample bodies: `docs/test-vectors-phone-auth.json`. Its `contract` section lists the exact request and response bodies of every public and device route; it is replayed against the real app by `server/tests/phoneauth/test_contract.py` and checked by the Android `AuthContractTest`. The routes below serve the **web** login page. The browser extension uses the same machinery (identifier rules, phantoms, rings, number matching, `uv`, the TOTP step, the limits and fatigue caps, which it shares with the web) through its own routes, `/oauth/phone/*` of [Extension OAuth](#extension-oauth), where `complete` yields an OAuth authorization code instead of a session. A request started on one set of routes is `404 not_found` on the other.

Flow: the browser `start`s with an email or mobile number and shows "Sign-in pending" with a 2-digit number. The account's
phones that advertise the heartbeat capability `phone_auth` get an encrypted [`auth` doorbell](#the-auth-doorbell); the phone
shows that number and two decoys, and posts a signed [decision](#post-apiv1deviceauthrequest_iddecision). The browser polls
`status` every 2 s and calls `complete`, which creates the session, or first asks for
the TOTP code (an approval with `uv=false` on a two-factor account).

**Identifier.** One string: containing `@` it is an email (matched case-insensitively against the account email);
otherwise a phone number in any format, normalised with `DEFAULT_REGION` to E.164 and matched against the account's
[mobile number](#get-apiv1accountmobile) **and** the SIM numbers its non-revoked devices report. It must resolve to
**exactly one** account; zero or several are a no-match. Only an active `user` account (local or Google-linked; administrators and
accounts that are not `active` do not match), not suspended, under 10 rings per hour, with at least one *ringable* phone (status `active`, push
token and key, capability `phone_auth`; at most 5 ring) gets a real request. **Every other case gets the identical answer**
through a *phantom* request that can only expire: the response never says whether an account or a phone exists, and the
FCM ring is sent from a background executor, never inside the request.

**Lifetime and states.** 120 s, single use; one active request per identifier: a new start with the same email or number
makes the older pending request `superseded`, whether or not either matched an account, so superseding reveals nothing.
Only one request per account rings: a start for the same account by its other identifier withdraws the older request from
the phones (they get `auth_resolved`), and that older request then behaves like a no-match: it stays `pending` and expires.
`pending -> approved -> completed`, `approved -> awaiting_code -> completed`, `pending -> denied | expired | cancelled |
superseded`, `approved | awaiting_code -> expired` (`complete` must follow an approval within 60 s, a TOTP code within
5 min). Rows are purged 24 h after creation.

**Fatigue limits.** At most 10 rings per rolling hour per account (starts + resends; beyond it starts are phantoms and
resends ring nothing). Three refusals within an hour (deny, wrong number, "It wasn't me") suspend phone sign-in for that
account for 1 h (audited as `auth.phone.suspended`; the account's verified email is told when SMTP is configured).
Password sign-in is not affected.

**Browser binding.** `start` returns `poll_secret` (256 bits); send it in the `X-Login-Secret` header on every later call.
It is never accepted from the URL (a query-string copy is ignored). For `client=web`, `start` also sets the binding cookie
`__Host-smsgw_plogin` (`smsgw_plogin` when `PUBLIC_URL` is plain http; HttpOnly, `SameSite=Strict`, `Path=/`, 180 s), which
`complete` and `cancel` require (`403 binding_mismatch`). The cookie only ties the browser to its request: every verified
step's answer re-issues it (a `status` poll carrying the matching cookie, and the `totp_required` answer of `complete`, which
re-issues it past the 300 s code window), so how long each step stays redeemable is decided by the request state alone. A
correct code inside the code window is accepted however long ago the request started; after it, `complete` is `410 expired`. Only SHA-256 hashes of both are stored.

### `GET /api/v1/auth/methods`

**public.** `200 {"password": true, "google": <bool>, "phone": <bool>}` (server settings only, nothing per account).

### `POST /api/v1/auth/phone/start`

**public**, no CSRF. Body `{"identifier", "client": "web"}`. Any other `client` (including `extension`) is `422 bad_client`;
any `label` is `422 bad_label`.
`200 {"request_id": "<22 base64url>", "number_to_match": 10-99, "expires_in": 120, "poll_secret": "<43 base64url>",
"poll_interval_ms": 2000}`, identical for phantoms (which get a random number too), plus the binding cookie for web.
`404 phone_signin_disabled`, `409 setup_required`, `422 invalid_identifier | bad_client | bad_label`,
`429 rate_limited` (10/min and 60/h per client IP, 5 per 15 min per identifier whatever its spelling, at most 500 pending
requests server-wide).

### `GET /api/v1/auth/phone/{request_id}/status`

**public** + `X-Login-Secret`. `200 {"status": "pending"|"approved"|"awaiting_code"|"denied"|"expired"|"cancelled"|
"superseded"|"completed", "expires_in", "resend_in"}` (seconds). `denied` carries no reason. A wrong secret or an unknown
id is `404 not_found`. 60/min per request and 240/min per IP.

### `POST /api/v1/auth/phone/{request_id}/resend`

**public** + `X-Login-Secret`. Rings the phones again (a new `push_id`, the same `st`). `200 {"resend_in": 30}`;
`429 rate_limited` during the 30 s cooldown or after 3 rings of the request (`Retry-After`), `409 not_pending`. Phantoms
answer the same.

### `POST /api/v1/auth/phone/{request_id}/cancel`

**public** + `X-Login-Secret` (+ the binding cookie for web). `200 {"ok": true}`, idempotent. A pending request becomes
`cancelled` and its phones get `auth_resolved`.

### `POST /api/v1/auth/phone/{request_id}/complete`

**public** + `X-Login-Secret`; `Content-Type: application/json` is required (`415` otherwise: a cross-site form cannot send
it, and a script needs a CORS preflight), and for web the binding cookie (`403 binding_mismatch`). Body (optional)
`{"code"}` | `{"recovery_code"}` (the TOTP step).
- `200 {"account", "csrf_token"}` and the session cookie (as `POST /api/v1/auth/login`; the session records
  `amr=phone`); `recovery_codes_remaining` is added after a recovery code.
- An approval with `uv=false` on an account with two-factor: `200 {"totp_required": true, "email_recovery": <SMTP
  configured>, "challenge"}` and the request becomes `awaiting_code` (5 min). Send `complete` again with the code. A wrong
  code is `401 {"error":"invalid credentials"}` and counts in the account's shared lockout. `challenge` is a normal
  half-login challenge: `POST /api/v1/auth/login/totp/email-recovery` accepts it unchanged.
- `409 not_approved` (not approved yet, refused, cancelled, superseded or already completed), `410 expired`, `404`.
  10/min per IP.
- A request awaiting the code whose account turned two-factor off since (the emailed recovery link) completes without a code.

### `DELETE /api/v1/tokens/current`

**token** or **extension token** (any scope; a session gets `401`, an administrator `403 admin_cannot_use_user_features`).
Revokes the bearer token itself (the extension's Sign out; an extension token needs its key proof like every request).
`200 {"ok": true}`.

### `GET /api/v1/device/auth/pending`

**device.** `200 {"requests": [<view>]}`: the pending, unexpired requests that target this phone and that it has not
answered. Call it when the app opens or resumes (covers a missed notification).

### `GET /api/v1/device/auth/{request_id}`

**device.** `200 <view>`, else `404` (not this account's request, not a target of it, or a phantom). The view is
`{"request_id", "status", "client": "web"|"extension", "label": null|"<extension label>", "requester": {"ip", "ua"}, "ts",
"exp", "account_id", "n", "st", "m", "server"}` (`extension` for a request from the extension's
[phone grant](#post-oauthphonestart), shown as "Browser extension (label)"); `ua` is a family + OS summary ("Chrome on Linux"), `server` the `PUBLIC_URL`, and `st` is `null`
unless the request is pending and this phone has not answered. Optional for the app: the decision is the authoritative check.

### `POST /api/v1/device/auth/{request_id}/decision`

**device** (the standard [signature](#signing-device-requests) over this exact body). Body `{"decision": "approve"|"deny",
"account_id", "mobile": "+61412345678"|null, "state", "chosen_number": 10-99|null, "decided_ts", "uv": true|false,
"reason"?: "declined"|"not_me"}`, echoing `aid`, `m` and `st` of the doorbell. Checked in this order, and a failure changes
nothing: the signature (`401`); a malformed body (`422 bad_decision`, also an approve with `chosen_number: null`); `account_id` is this phone's account and the phone is a target (`404`); `SHA-256(state)`
matches this phone's state (`422 bad_state`), the state is unused (`409 already_decided`), the request is pending
(`409 already_decided`) and unexpired (`409 expired`); `mobile` equals the expected value (`422 bad_mobile`); `decided_ts`
is within 300 s of the server time (`422 bad_ts`). The `mobile` of a deny echoes `m` too. Then the phone's state is used up
and the request moves once (compare-and-swap): approve with `chosen_number == n` -> `approved` (storing `uv`); approve with
another number -> `denied` (wrong number); deny -> `denied` (`declined` unless `reason` says `not_me`). The other phones get
`auth_resolved`. `200 {"status": "approved"|"denied"}`. 30/min per phone. Audited (`auth.phone.approve | deny`, or `oauth.phone.approve | deny`
for an extension request; ids only).

### The `auth` doorbell

Sealed like every [doorbell](#doorbell-fcm-push), one per target phone and ring. Plaintext (sorted keys, compact):
`{"aid","challenge_key","exp","m","n","push_id","rid","server_url","st","ts","type":"auth","v":1}`: `rid` request id, `ts`
request time and `exp` expiry (Unix seconds, `exp = ts + 120`), `aid` the account id (must equal the paired account's
id), `n` the correct number (10-99), `st` this phone's single-use state (22 base64url), `m` the expected mobile: the
identifier when the sign-in used a number, else the phone's default-SIM number when it reports one, else `null`. The phone
picks two distinct decoys (10-99, not `n`) itself. `push_id` is fresh for every ring (`auth-<32 hex>`), so a resend has a
new `push_id` and the same `st`; the payload is fixed per `push_id`. `auth_resolved`:
`{"challenge_key","push_id","rid","server_url","type":"auth_resolved","v":1}` (`push_id` `auth-resolved-<32 hex>`).

The capability: `POST /api/v1/device/heartbeat` / `register` `"caps"` gains `"phone_auth"` while the app's *Approve sign-ins
on this phone* is on (absent `caps` leaves the stored value unchanged; a list without it turns approvals off).

### `GET /api/v1/account/mobile`

**session**, user. `200 {"mobile": "+61412345678"|null, "phone_signin": {"enabled", "sim_numbers_known": <count>,
"approving_devices": [{"id", "name"}]}}`. SIM numbers are counted, never shown here.

### `PUT /api/v1/account/mobile`

**session**, user. `{"mobile", "password", "code"?|"recovery_code"?}` (the password, plus a TOTP or recovery code when
two-factor is on; the shared lockout applies, `403 invalid_credentials`). Normalised to E.164, stored encrypted with a
server-wide lookup index; unique per server. `200` (as GET), `422 invalid`, 5 changes per hour per account. Audited
`account.mobile.set` (no number).
`409 {"error":"number_registered_elsewhere","message":"This phone number is already registered on another account. Contact
the server administrator."}` (Task 74b, see [Number uniqueness](#number-uniqueness-one-account-per-phone-number)) when another
account holds the number as its mobile field **or as the SIM number of one of its (non-revoked) phones**; the account's own SIM
numbers are fine. The same answer whoever holds it; the refusal is audited for the administrator and the holder's phones get a
`notice`.

### `DELETE /api/v1/account/mobile`

**session**, user. `{"password", "code"?|"recovery_code"?}`. Clears the number. `200` (as GET). Audited
`account.mobile.clear`.

## Extension OAuth

The browser extension registers with the server by **OAuth 2.0 authorization code + PKCE** (RFC 7636, `S256` only) whose code is
granted by a **phone approval** (the pattern of OpenID CIBA / the device grant): the user enters an email or mobile number in the
extension, approves on their registered phone (number matching, as the web's [Phone sign-in](#phone-sign-in)), and the extension
exchanges the code for an **extension token**: kind `extension`, scopes `read` + `send`, never `admin`, label
`Browser extension (<label>)`, and **bound to a key pair the browser created** (non-extractable ECDSA P-256, like RFC 9449 DPoP).
This is the only way an extension token is created: every one is authorised on the registered phone (there is no browser-window
consent route; `/oauth/authorize` does not exist). Phone sign-in must be on (`phone_signin_enabled` and push messaging);
otherwise the `/oauth/phone/*` routes answer `404 phone_signin_disabled` and the extension cannot sign in. Design:
`docs/superpowers/specs/2026-12-26-extension-oauth-design.md` (§9). Test vectors (a published **test-only** key, PKCE pairs including
RFC 7636 Appendix B, request -> signing string -> signature cases): `docs/test-vectors-extension-oauth.json`, checked by
`server/tests/oauth/test_vectors.py` and the extension tests.

| Constant | Value |
|---|---|
| `client_id` | `smsgw-extension` (one public client, no secret) |
| `redirect_uri` | exactly `urn:smsgw:phone` (a fixed sentinel, not a URL: nothing is ever redirected) |
| PKCE | `code_challenge_method=S256` only; `code_verifier` 43-128 chars `[A-Za-z0-9._~-]`; `code_challenge = base64url(SHA-256(verifier))` (43 chars) |
| Code | 32 random bytes base64url (43 chars), stored as SHA-256 only, single use, valid 60 s; rows are purged after a day |
| Key | the 65-byte uncompressed P-256 point `04‖X‖Y` (`exportKey("raw")`), base64url without padding; `key_thumbprint = base64url(SHA-256(those 65 bytes))`; signatures are raw `r‖s` (64 bytes) base64url |
| Skew | proof timestamps within ±300 s |
| Cap | at most 10 live extension tokens per account (the oldest is revoked, audited `token.revoke.cap`) |

The four `/oauth/phone/*` routes are **public** (no session, no CSRF token, no API token; an extension token presented to them gets
`403 extension_token_route_not_allowed` like every route outside the [allow-list](#extension-token-allow-list)), JSON, and
`Cache-Control: no-store`. They are the web phone sign-in with client kind `oauth`: the same identifier resolution, the identical
phantom answer for an unknown, ineligible (administrator, not active, suspended, over the hourly ring cap) or unringable account,
one active request per identifier (a new start supersedes the older one, which is how the extension's **Resend** works), the same
limits (shared with the web routes: 10/min and 60/h per IP and 5 per 15 min per identifier for start, 240/min per IP and 60/min per
request for status, 10/min per IP for complete, 500 pending requests server-wide) and the same fatigue caps. There is no binding
cookie: the poll secret in `X-Login-Secret` (never in the URL) is the proof. The phone sees the request as
`client: "extension"` with the label. Audited `oauth.phone.start` (phantoms too), `oauth.phone.approve | deny`,
`oauth.phone.complete`: request ids truncated to 8 characters, never the identifier, a number or a code.

### `POST /oauth/phone/start`

Body `{"client_id":"smsgw-extension","identifier":"<email or mobile number>","code_challenge","code_challenge_method":"S256",
"key_thumbprint","label"?}` (`label` 1-40 chars `[A-Za-z0-9 ._()-]`, shown on the phone and used in the token label).
`200 {"request_id": "<22 base64url>", "number_to_match": 10-99, "expires_in": 120, "poll_secret": "<43 base64url>",
"poll_interval_ms": 2000}`, exactly the web start answer and identical for phantoms. The request stores the challenge,
thumbprint and label (never a verifier or key). `401 {"error":"invalid_client"}` (wrong `client_id`),
`400 {"error":"invalid_request"}` (method not `S256`, a challenge or thumbprint that is not 43 base64url characters, a bad label),
`422 invalid_identifier`, `404 phone_signin_disabled`, `409 setup_required`, `429 rate_limited` (`Retry-After`).

### `GET /oauth/phone/{request_id}/status`

`X-Login-Secret`. As the web [status](#get-apiv1authphonerequest_idstatus): `200 {"status": "pending"|"approved"|
"awaiting_code"|"denied"|"expired"|"cancelled"|"superseded"|"completed", "expires_in", "resend_in"}`; `404 not_found` for a
wrong secret, an unknown id or a web request.

### `POST /oauth/phone/{request_id}/cancel`

`X-Login-Secret`. `200 {"ok": true}`, idempotent; a pending request becomes `cancelled` and its phones get `auth_resolved`.
`404` as for status. 60/min per IP.

### `POST /oauth/phone/{request_id}/complete`

`X-Login-Secret`, `Content-Type: application/json` (`415` otherwise). Body (optional) `{"code"}` | `{"recovery_code"}` (the TOTP
step).
- Approved (and, on a two-factor account, `uv=true` or the code accepted): `200 {"code": "<43 base64url>", "expires_in": 60}`
  (plus `recovery_codes_remaining` after a recovery code): an authorization code bound to the request's challenge, thumbprint and
  label, scopes `read send`, redirect `urn:smsgw:phone`. **No token and no session** are created here.
- An approval with `uv=false` on a two-factor account: `200 {"totp_required": true, "email_recovery": <SMTP configured>,
  "challenge"}` (the request becomes `awaiting_code`, 5 min). `challenge` is a normal half-login challenge:
  [`POST /api/v1/auth/login/totp/email-recovery`](#post-apiv1authlogintotpemail-recovery) accepts it unchanged ("Lost your
  authenticator?"); once the emailed link turned two-factor off, `complete` gives the code without asking again. A wrong code is
  `401 {"error":"invalid credentials"}` and counts in the account's shared lockout.
- `409 not_approved`, `410 expired`, `404` (as the web complete).

### `POST /oauth/token`

**public** (no session, no CSRF). JSON body
`{"grant_type":"authorization_code","code","code_verifier","redirect_uri":"urn:smsgw:phone","client_id":"smsgw-extension","public_key"}`
and the [proof headers](#key-bound-tokens) over `POST|/oauth/token|sha256hex(raw body)|<ts>` signed by the private key of
`public_key` (proof of possession at redemption). In one transaction the server claims the code (exists, unexpired, unused:
marked used atomically, even if a later check fails), then checks `redirect_uri` is exactly `urn:smsgw:phone` (the code's),
`base64url(SHA-256(code_verifier)) == code_challenge` (constant time), `thumbprint(public_key) == key_thumbprint`, and that the
proof verifies, is within ±300 s and not replayed; then it issues the token with that key.
- `200 {"access_token":"smsgw_...","token_type":"key-bound","scope":"read send","token_id","label","key_thumbprint"}`,
  `Cache-Control: no-store`. Audited `oauth.token.issue` (`key=<thumbprint prefix 8> via=phone`) and `token.bound`.
- `400 {"error":"invalid_grant"}` for **every** code / verifier / redirect / key / proof mismatch (never saying which).
  **Code reuse**: a second redemption of a used code revokes the token that code produced and answers `invalid_grant`
  (RFC 6749 §10.5; audited `oauth.code.reuse`).
- `400 invalid_request` (not a JSON object, a missing or non-string field), `400 unsupported_grant_type`,
  `401 invalid_client` (wrong `client_id`), `429 rate_limited` (30 per minute per client IP, `Retry-After`).

The login page's `next` (unrelated to the extension now) is honoured only for a same-origin path (and query): it must start with
a single `/`, contain only printable ASCII without spaces or backslashes and be at most 2048 characters; `//host`, `/\host`,
`https://...`, `javascript:` and the like are ignored (the user lands on the normal home page).

### Key-bound tokens

A token with a key (every extension token) is accepted **only** with `Authorization: Bearer <token>` and

- `X-Key-Timestamp: <unix seconds>`
- `X-Key-Signature: <base64url raw r‖s>` over `METHOD|<path>[?<query>]|sha256hex(body)|<ts>`

`<path>[?<query>]` is the request target **exactly as sent on the wire, still percent-encoded** (what `fetch` sends:
`/api/v1/messages?conversation=%2B61412345678`), without a trailing bare `?`. The server reads it from `REQUEST_URI` /
`RAW_URI` (waitress, gunicorn); behind a server that gives no raw target it accepts the decoded path re-encoded the way
`encodeURIComponent` encodes it. The body is the raw bytes; an empty body hashes as SHA-256 of nothing
(`e3b0c442...b855`). Failures, checked only **after** the bearer matched a live token (so they reveal nothing without one):
`401 {"error":"key_proof_required"}` (a proof header missing), `401 {"error":"key_proof_invalid"}` (bad or malformed
signature, wrong key, or an exact repeat of a signature already accepted inside the window), `401 {"error":"key_proof_skew"}`
(timestamp outside ±300 s). A token of kind `extension` without a key never authenticates (`401 authentication required`).
A key-bound token is never a session, cannot be unbound or re-bound, and `DELETE /api/v1/tokens/current` needs the proof too.

### Extension token allow-list

Deny by default, enforced in one place (the token check every request passes, before any route runs). An extension token may
call exactly:

| Method + route | Why |
|---|---|
| `POST /api/v1/messages` | send an SMS, or an MMS of text + `attachments` (staged ids of the account; a body with a `subject` is refused) |
| `POST /api/v1/attachments` | stage one picture for an MMS (raw body; `?thumb_of=` is refused) |
| `GET /api/v1/messages`, `GET /api/v1/messages/{job_id}` | read a conversation, check a job |
| `GET /api/v1/conversations` | the messages list |
| `GET /api/v1/contacts` (with `q`, `cursor`, `limit`) | read-only: names for numbers, recipient suggestions |
| `GET /api/v1/devices` | the device / SIM choice when sending |
| `DELETE /api/v1/tokens/current` | sign out |
| `GET /api/v1/events` | live contacts updates: **only** `contacts.synced` and `contacts.changed` (see [the extension stream](#extension-token-streams)) |

Everything else (every other `/api/v1` route, the web pages, `/oauth/*`, `/healthz`) answers
`403 {"error":"extension_token_route_not_allowed"}`. When the request carries an `Origin` header whose scheme is not
`chrome-extension://` or `moz-extension://` (a web page's script), it is `403 {"error":"extension_token_origin"}`; a missing
`Origin` is not refused. That check is defence in depth, not a security boundary (a non-browser client sets or omits any header):
the key binding is what stops a copied token. `server/tests/oauth/test_extension_allowlist.py` walks every registered `/api/v1`
route and method and fails unless the allowed set is exactly this table.

**Pictures (MMS) from the extension.** `POST /api/v1/attachments` with an extension token is the [upload](#post-apiv1attachments)
of a session or API token with the key proof over the **raw bytes** (`sha256hex` of the body as sent). The body cap is the same
`MMS_MAX_ATTACHMENT_BYTES` (checked from `Content-Length` before the proof reads the body, `413 payload_too_large`), not the
app-wide 1 MiB. `POST /api/v1/messages` with `attachments` then follows every [MMS rule](#mms-picture-messages) unchanged
(`403 mms_disabled`, `409 device_lacks_mms`, `422 unknown_attachment` for another account's, expired or already-sent ids,
`too_many_attachments`, `mms_too_large`, the hourly MMS limit). The extension stays text + pictures only: a `subject`, a
`thumb_of` upload and every other attachment route (`DELETE`/`GET /api/v1/attachments/{id}`) answer
`403 extension_token_route_not_allowed`. Tests: `server/tests/oauth/test_extension_attachments.py`.

## Device protocol

For implementers of the Android app or other clients that act as a phone. A device first pairs, then makes **signed**
requests.

### `GET /api/v1/device/bootstrap`

**public** (no authentication). The non-secret half of the pairing QR, so a phone can pair with just the server host
and the one-time **code** (no QR scan): `200 {"v":1,"server_url":"<PUBLIC_URL>","pk":"<server public key PEM>","fcm":{"projectId","applicationId","apiKey","gcmSenderId"}?}`
(`fcm` is absent until FCM client options are saved). This is exactly the QR payload minus `token` and `expires`
(both come from one builder) and never contains anything secret or per-account. Sent with `Cache-Control: no-store`.
Rate limit 60/hour per client IP (`429` + `Retry-After`). `503 {"error":"not_ready"}` if the server signing key is unavailable.
The app fetches it from the host the user typed, then calls [`POST /api/v1/device/register`](#post-apiv1deviceregister) with `code`.
Trust note: it is served from the host the user typed, so over plain HTTP it proves nothing; use `https`.

### `POST /api/v1/device/register`

Complete pairing. **public** (the one-time token or code is the proof). Rate limits: 10/min per IP and 10 per 15 min per
token/code. Body:

```json
{"token": "<from the QR>"  /* or "code": "ABCD2345" */,
 "fcm_token": "<FCM registration token>", "name": "Pixel 8",
 "device_pubkey": "<PEM or base64 SPKI DER; EC P-256 or RSA >= 2048>",
 "signature": "<base64 signature of the string `fcm_token|proof`>",
 "sims": [{"subscription_id": 1, "number": "+61412345678", "label": "SIM 1"}],
 "hardware_id": "<optional: 64 lowercase hex = SHA-256 of a per-install identifier>"}
```

`proof` in the signed string is the exact `token` (or `code`) value sent. The signature is ECDSA-SHA256 (DER, for EC keys)
or RSASSA-PKCS1-v1_5-SHA256, made with the private key that matches `device_pubkey`.
`201 {"device_id","device_auth":"smsgwd_...","push_key_b64":"<32 bytes>","account":{"display":"ph…@aspedia.net"}}`;
`device_auth` and `push_key_b64` are shown once and must be stored by the phone. Errors: `400` (bad field or signature),
`404` unknown token, `410` used or expired, `422` invalid `hardware_id`, `422 {"error":"bad_fcm_token"}` (the same rule as
[`PUT /api/v1/device/fcm-token`](#put-apiv1devicefcm-token): 20..4096 characters from `A-Za-z0-9_:-`; checked before the
code is looked up, so it is not spent; the log records only the length and character classes, never the token),
`403 {"error":"device_blocked"}` (see below).

**`hardware_id` and duplicate-free pairing.** The app sends `hardware_id` = SHA-256 (lowercase hex, exactly 64 chars) of
`"smsgw-hw-v1:" + ANDROID_ID`; it is an opaque, per-install identifier, not a secret, and is never logged or returned.
Anything else (wrong length, upper case, non-hex, non-string) is `422` and the one-time code is not spent. It is optional:
without it the device is always inserted as a new row (legacy behaviour; old rows without one are never merged).
Once the one-time code has authorised a pairing for an account, if that account already has a device with the same
`hardware_id`, the server **re-pairs it in place** instead of adding a duplicate: in one transaction it replaces the
public key, `device_auth`, push key and FCM token, sets the status to `active` (from `revoked`, `unreachable` or `unregistered`),
replaces the SIM list with the request's, and resets the heartbeat fields; the `id`, `name`, default SIM (if that SIM is still
present), `created_ts`, contacts and message history are kept. The device's `queued` jobs are failed and its `leased`
jobs become `unknown` (reason `device_repaired`; nothing is ever resent). The reply has the same shape as a fresh
registration plus `"repaired": true` (absent on a fresh insert), and the audit log gets `device.repair`. The previous
`device_auth` stops working (`401 device_unknown`). The match is per account: another account with the same
`hardware_id` is refused (Task 74b, below) while that device is not revoked. Two concurrent registrations for the same `(account, hardware_id)` end in one row
(a unique constraint arbitrates; the loser updates the winner's row).
A device an administrator **blocked stays blocked**: re-pairing it answers `403 {"error":"device_blocked"}`, writes
nothing and leaves the code unused.

**Number uniqueness (Task 74b).** A phone number and a phone are registered on **one account at a time**. The registration
is refused with `409 {"error":"number_registered_elsewhere","message":"This phone number is already registered on another
account. Contact the server administrator."}` when one of the request's SIM numbers (normalised to E.164) is held by
another account (the SIM of one of its non-revoked devices, or its mobile field), or when another account has a non-revoked
device with the same `hardware_id`. Nothing is written and the code is **not spent** (the check, the code's consumption and the
device write are one transaction): it can be used again once the holder has removed the device, within its 15 minutes. The
same `hardware_id` on the **same** account is still the in-place re-pair above. See
[Number uniqueness](#number-uniqueness-one-account-per-phone-number) for the audit entry and the notice.

**`account`.** `account.display` is a masked label for the phone to show which account it is paired to: the user's
email if one is set (`ph…@aspedia.net`: the first 2 characters of the local part, an ellipsis, the domain), otherwise the
username (`me…`). Names of 3 characters or fewer keep only the first character (`a…@x.org`, `a…`). It is not a
secret, but it is masked on purpose and it is never the account id. The same object is in the heartbeat reply.

### Signing device requests

Every other `/api/v1/device/*` call carries:

| Header | Value |
|---|---|
| `Authorization` | `Bearer <device_auth>` |
| `X-Device-Timestamp` | Unix seconds (integer); must be within 300 s of server time |
| `X-Device-Signature` | base64 signature (same algorithm as registration) of the string below |

Signed string (UTF-8):

```
METHOD|PATH|SHA256_HEX(body)|TIMESTAMP
```

`METHOD` upper case; `PATH` is the request path plus query string as the server reconstructs it (`/api/v1/device/jobs/pull`,
or `/path?x=1`; the path is percent-decoded, the query string is not, see the notes below); `SHA256_HEX` is the lowercase hex SHA-256 of the raw request body (of the empty string for no body);
`TIMESTAMP` is the header value. See [Notes for client implementers](#notes-for-client-implementers) for exactly which
path string the server signs. Failure of any check is a `401`; see [Device authentication errors](#device-authentication-errors)
for the three possible bodies. **Replay:** a request whose signature the server already accepted (same device, same
`X-Device-Signature`) is refused with the generic `401` while its timestamp is inside the 300 s window; sign every request
afresh (the app's ECDSA signatures differ on every call, so a genuine retry with a new timestamp is never affected). The generic `{"error":"device authentication failed"}` (unregistered/blocked/disabled/pending device, an owner account that is not `active` (disabled, rejected, pending, ...), stale clock, bad signature, missing headers) never says which. Disabling a user therefore locks out their phones immediately; re-enabling restores access.

### Device authentication errors

Every device-authenticated endpoint (`heartbeat`, `jobs/pull`, `jobs/{id}/report`, `fcm-token`, `contacts`, `contacts/changes`, `messages`, `sync-cursor`) answers a refused call with one of:

| Body | Meaning | Phone action |
|---|---|---|
| `401 {"error":"device_unknown"}` | A well-formed request (Bearer, signature and timestamp headers present, timestamp within 300 s) whose bearer matches no device: the device was removed (or the server lost its database). | **Wipe the local pairing.** |
| `401 {"error":"device_revoked"}` | The bearer belongs to a revoked device and the request signature verified with its key. | **Wipe the local pairing.** |
| `401 {"error":"device authentication failed"}` | Everything else: bad signature, a replayed signature, clock skew (> 300 s), missing/odd headers, blocked, unregistered, disabled or pending device, inactive owner. | Do **not** wipe. Retry later, check the phone clock. |

**Stable contract for the phone:** on exactly `device_unknown` or `device_revoked`, received over TLS validated against the
paired server, the app wipes its pairing (and ledger, work, FCM token state) and shows "This phone was removed from the server".
Never on a generic 401, 403, 5xx or a network error (a wrong clock yields the generic 401). Clock skew is checked before the device
lookup, so a skewed request can never produce `device_unknown`.

Security notes. `device_unknown` is returned only for a bearer hash with no row; the bearer is a 256-bit secret, so it is not
an oracle for device ids and says nothing about whether an id exists. `device_revoked` is returned only after the signature
verified, so only the real phone learns it. Refused device calls are rate limited per client IP (300 per minute, then `429 rate_limited`).

### `POST /api/v1/device/jobs/pull`

Lease the next queued send job for this device. **device.** Send an empty body. `204` when nothing is queued. Otherwise
`200` with the manifest as the body and `X-Manifest-Signature: <base64 RSASSA-PKCS1-v1_5-SHA256 over the exact body bytes>`,
verifiable with the server public key (`pk`) from the pairing QR. Verify before sending. The manifest is compact JSON with
sorted keys:

```json
{"challenge":"<random b64>","job_id":"...","lease_expires":1798080000,"sim_subscription_id":1,"text":"hello","to":"+61412345678"}
```

The lease lasts `LEASE_S` (default 120 s); a job not reported in time becomes `unknown` and is never offered again.

### `POST /api/v1/device/jobs/{job_id}/report`

Report progress. **device.** Body `{"state":"sent"|"delivered"|"failed", "segments":{"total","sent","delivered","failed"}?, "reason"?}`.
Segment counts roll up (`failed` if any segment failed, `delivered` when all delivered, `sent` when all sent; partial
progress keeps the state). `200 {"id","state"}`. Repeats are idempotent. Late reports on `unknown`/`expired` jobs are
accepted and set the truth; an `expired` job (never leased) takes no report (`409 invalid_transition`). An `mms_message_id`
is recorded only with an accepted report, and only the first time. `400` body not a JSON object; `422 bad_state | bad_segments`;
`403 not_leasing_device` (another phone of the same account), `404 not_found` (unknown, or another account's job),
`409 invalid_transition`.

### `POST /api/v1/device/messages`

Upload SMS (received, and sent from the phone's own app). **device.** Body
`{"messages":[{"device_msg_id":"<stable id, 1-128 chars>","direction":"in"|"out","address":"+61...","body":"...","sim_subscription_id":1,"ts_ms":1798070000000}]}`
(max 100 per call, bodies up to 5000 chars; all-or-nothing). Inbound addresses that are not valid numbers (alphanumeric
sender ids, short codes) are accepted as-is (up to 64 chars); outbound addresses must be E.164. Re-uploading the same
`device_msg_id` is a duplicate, not an error. An `out` upload that is the gateway's own job (same device and recipient, equal body,
within 10 minutes of the job's `created_ts`, job not yet claimed) is **not stored**: the job records `matched_device_msg_id`, it
counts in `matched`, and it is still acked (re-uploading it is idempotent). `200 {"stored","duplicates","matched","acked":["<device_msg_id>"...]}`;
`400 bad_request`; `422` with `bad_device_msg_id | bad_direction | bad_body | bad_ts | bad_sim | bad_address | too_many_messages`
(`detail` names the offending index). New inbound messages fire `message.received` webhooks.

### `GET /api/v1/device/sync-cursor`

**device.** `200 {"max_ts_ms": <latest message timestamp already stored for this device, or null>}`; when answering a `sync`
doorbell the phone uploads SMS from one day before it, once it has done one full upload in this pairing (everything before that,
and when the value is `null`).

### `POST /api/v1/device/heartbeat`

**device.** Body (all optional): `{"battery": 0-100, "network": "wifi", "app_version": "1.0.0", "unrestricted_battery": true,
"interval_s": 60-86400, "sims": [{subscription_id, number, label}]}`. Strings up to 32 chars. `sims`, when present, replaces
the device's SIM list. A SIM whose number another account holds (Task 74b) is stored **without its number** (not indexed, so
it can never identify this account) and listed in `"sims_withheld": [subscription_id...]`; the heartbeat itself succeeds.
`200 {"server_time", "interval_s", "account":{"display"}, "sims_withheld"?: [...], "contacts_changes_pending": true}` (`contacts_changes_pending` is present, as `true`, only while web contact changes wait for this phone: fetch them even if the `contacts_apply` push was missed; the masked label, see [register](#post-apiv1deviceregister)). An `unreachable` device returns to `active`; this is the only status change a heartbeat makes, and it is a compare-and-swap (`WHERE status='unreachable'`), so a block, removal or `unregistered` flag that lands while the heartbeat is in flight always stays. `400 bad_request`.
A device that has not been heard from for 2x its interval is reported `stale` and triggers `device.offline`.

### `GET /api/v1/device/account`

**device** (same authentication and gates as the other device endpoints: `401 device_unknown`, `device_revoked`, or the
generic `401` for a blocked/unregistered device or a disabled owner). Rate limit 120 per minute per device; `Cache-Control: no-store`.
`200 {"account_id","email","username","display"}`: the device's **own** owner, **unmasked** (`email` is `null` when the account has none;
`display` is the masked label also returned by register and heartbeat). Never another account, never credentials, no role.
Administrators cannot own devices, so the answer is always a user account.

### `PUT /api/v1/device/fcm-token`

**device** (repair-path variant). Body `{"fcm_token": "<20..4096 characters from A-Z a-z 0-9 _ : ->"}` (the FCM token alphabet;
anything else, Unicode, zero-width or bidi characters included, is `422`). Replaces the
FCM registration token the server rings. `200 {"ok":true,"status":"<online|stale|unreachable>"}`; the token is
never echoed. Idempotent: an unchanged token returns `200` and writes nothing (no audit entry).

Status rules: unlike every other device endpoint this one **also accepts an `unregistered` device** (the server marked it
when FCM said the token was gone; refusing it would make recovery impossible). On success an `unregistered` device returns
to `active` and its offline notification re-arms (`offline_notified` is reset **only when restoring**, not on every successful
PUT; heartbeats re-arm it otherwise); queued jobs that were already failed `device_unregistered` stay failed.
`blocked`, `disabled`, `pending` devices, devices whose owner account is not `active`, a bad signature or a stale timestamp all get
the generic `401 {"error":"device authentication failed"}`; a revoked device gets `401 device_revoked` and an unknown bearer `401 device_unknown`. An `unreachable` device
stays `unreachable` until its next heartbeat. The write is two (rarely three) conditional updates in **one transaction**,
each re-checking the status: if the owner unpairs or blocks the device while the request is in flight, the token is **not**
written, the device is not reactivated and the reply is the same generic `401`. The `status` in the reply is the one that
transaction saw (read before it committed), so it is always `online`, `stale` or `unreachable`, never a status a later
block or removal set. A late FCM `UNREGISTERED` answer for a token the device has since replaced is ignored (the next doorbell retry uses the
new token). When FCM does answer `UNREGISTERED` for the current token, the `unregistered` flag (a compare-and-swap on
that token, from `active`/`unreachable` only) and the failure of the device's queued jobs (`device_unregistered`) are one
transaction, and the device list gets a live `device.updated`. An administrator can block an `unregistered` device; it then stays blocked.

Errors: `400` body not a JSON object; `422 bad_fcm_token` (missing, not a string, length outside 20..4096, any character
outside `A-Za-z0-9_:-`); `429 rate_limited` (10 per hour per device, `Retry-After`). Audited as `device.fcm_token.update`
(device id and `changed=true|false`, never the token).

## MMS (picture messages)

Design: `docs/superpowers/specs/2026-12-25-mms-design.md`. MMS **receive** is a normal feature; MMS **send** is **Beta**, off
on each phone until the user turns on "MMS sending (Beta)" in the app (the phone then advertises `mms_send`). The app is
not the default SMS app: the phone's own messaging app downloads received MMS, the gateway reads them afterwards. Bytes
travel as raw bodies (`application/octet-stream` or the file's type), never base64 inside JSON. Attachments are
envelope-encrypted at rest (one ciphertext blob may serve several recipients' jobs), names and digests too; only the
allow-listed type and the size are stored in plaintext. Administrators never see attachments, names or types
(`GET /api/v1/admin/overview` shows only the server-wide `attachment_bytes`). `MMS_ENABLED=false` switches it all off
(`403 mms_disabled`; received MMS keep their text, their parts show as not available).

**Types.** Send allow-list: `image/jpeg`, `image/png`, `image/gif`, `image/webp`, `video/mp4`, `video/3gpp`, `audio/mpeg`,
`audio/mp4`, `audio/aac`, `audio/amr`, `text/vcard` (`text/x-vcard` is accepted and stored as `text/vcard`), `text/plain`.
HEIC/HEIF (and AVIF) are refused (`422 unsupported_type`, "convert it to JPEG"). The server sniffs magic bytes only (JPEG,
PNG, GIF, RIFF-WEBP, ISO-BMFF `ftyp` brands, ID3/MPEG frame sync, ADTS, `#!AMR`, `BEGIN:VCARD`, UTF-8 text; vectors in
`docs/test-vectors-mms.json`) and never decodes media: the declared type must agree with the sniffed family, else
`422 type_mismatch`. A received part is stored with its declared allow-listed type when the bytes agree, else the type the bytes
clearly are, else `application/octet-stream`. A part declared as SVG, HTML, XML or anything else script-capable is stored
as `application/octet-stream`; a part declared `text/plain` whose bytes are UTF-8 text stays `text/plain` even when that text is
HTML or SVG markup (safe: parts are always served as an attachment with `nosniff` and a sandbox CSP, never rendered). Names are encrypted at rest and pass the shared display sanitiser when listed or served (path
separators and control characters removed, at most 100 characters).

**Limits** (environment, see docs/self-hosting.md): `MMS_MAX_ATTACHMENT_BYTES` (2 MiB, one upload), `MMS_MAX_ATTACHMENTS` (10 per
MMS), `MMS_SEND_FALLBACK_LIMIT` (300 KiB when the SIM's carrier limit is unknown), `MMS_MAX_PART_BYTES` (8 MiB, one received part),
`MMS_MAX_MESSAGE_BYTES` (16 MiB, all parts of one received MMS), `MMS_QUOTA_BYTES` (1 GiB ciphertext per account),
`MMS_STAGED_TTL_S` (86400: an upload never sent is deleted), `LEASE_MMS_S` (600), `MMS_SEND_RATE_PER_HOUR` (30 per account,
counted per recipient, on top of `SEND_RATE_PER_MIN`).

**Retention.** Attachments follow their message: they are deleted with the message or job (`DELETE /api/v1/messages/{entry_id}`),
with the device (removal) and with the account, and their blobs go in the same transaction unless another job of the same
upload still uses them. A scheduler sweep every 10 minutes deletes expired uploads and any blob nothing references.

### `POST /api/v1/attachments`

Stage one file for an MMS. **session or token** (scope `send`; a session needs `X-CSRF-Token`; an
[extension token](#extension-token-allow-list) too, with the key proof over the raw bytes and without `thumb_of`). Rate limit 30 per minute per
account. Body: the raw file bytes; headers `Content-Type` (the file's type) and optional `X-Filename` (percent-encoded UTF-8,
at most 255 characters kept). Optional query `?thumb_of=<staged id>` uploads a browser-made thumbnail (`image/jpeg`, at most 64 KiB)
for one of your staged uploads. The body cap (`MMS_MAX_ATTACHMENT_BYTES`) is checked from `Content-Length` before anything is
read and enforced while a chunked body streams.

`201 {"id","content_type","size","expires_ts"}` (the upload is deleted at `expires_ts` unless sent).
Errors: `413 payload_too_large`; `422 unsupported_type | type_mismatch | empty | unknown_attachment` (bad `thumb_of`);
`422 quota_exceeded`; `403 mms_disabled`; `403 token lacks send scope`; `401`; `403 admin_cannot_use_user_features`; `429`.

### `DELETE /api/v1/attachments/{id}`

Remove a staged upload (the chip's "x"), its thumbnail and its blob. **session or token** (scope `send`; CSRF). `200 {"ok":true}`;
`404 not_found` (unknown, another account's); `409 in_use` once it was sent (the id then belongs to the first recipient's job).

### `GET /api/v1/attachments/{id}`

The plaintext bytes, owner only. **session or token** (scope `read`; a device-bound token sees only attachments of its
device, never staged uploads). `?thumb=1` returns the thumbnail (`404` when there is none). `404 not_found` for another
account, a part that has not arrived (`pending`) or is `missing`. Rate limit 600 per minute per account (thumbnails of a
long thread load one request each). Supports one `Range: bytes=a-b` / `bytes=a-` / `bytes=-n` (`206` + `Content-Range`;
`416` with `Content-Range: bytes */<size>` when unsatisfiable or for several ranges). Response headers, exactly (the
app-wide security-header hook does not change them):

| Header | Value |
|---|---|
| `Content-Type` | the stored type |
| `Content-Disposition` | `inline` for allow-listed image/audio/video types, else `attachment`; `filename="<ASCII>"; filename*=UTF-8''<percent-encoded>` (RFC 6266) |
| `Content-Security-Policy` | `sandbox; default-src 'none'; img-src 'self'; media-src 'self'` |
| `X-Content-Type-Options` | `nosniff` |
| `Cross-Origin-Resource-Policy` | `same-origin` |
| `Cache-Control` | `private, no-store` |
| `Accept-Ranges` | `bytes` |

**Sending an MMS.** Upload each file (above), then `POST /api/v1/messages` with `"attachments": ["<staged id>", ...]` (at most
`MMS_MAX_ATTACHMENTS`, in the order they should appear) and optional `"subject"` (at most 40 characters; a subject needs
attachments). `text` may then be empty or absent. A `to` list creates one MMS job per recipient sharing the blobs; the first
job takes over the staged ids. The total (sizes + UTF-8 text + subject + 2 KiB estimated PDU/SMIL overhead) must fit the SIM's
carrier limit from the heartbeat (`sims[].mms_max_bytes`, else `MMS_SEND_FALLBACK_LIMIT`). An `Idempotency-Key` replay returns
the same jobs and never takes the staged ids twice. New errors: `422 unknown_attachment` (unknown, another account's,
expired, already sent, listed twice) | `too_many_attachments` | `mms_too_large` (`detail` = the limit in bytes) | `bad_subject`;
`409 device_lacks_mms` (the phone does not advertise `mms_send`: an old app, or its Beta toggle is off); `403 mms_disabled`;
`429` (hourly MMS limit). MMS jobs end at `sent` (the carrier's MMS centre accepted it); there is no `delivered` for MMS.
Failure reasons from the phone: `mms_error_<name>` (Android `SmsManager.MMS_ERROR_*`, e.g. `mms_error_data_disabled`,
`mms_error_no_data_network`, `mms_error_invalid_apn`), `mms_rejected_<status>`, `mms_too_large`,
`attachment_download_failed`, `interrupted_before_send`; a queued MMS job whose phone never advertised `mms_send` fails
`device_lacks_mms` at `JOB_TTL_S`.

**Listing.** In `GET /api/v1/messages` and `GET /api/v1/search` an MMS entry (phone message or job) carries `"kind":"mms"`,
`"subject"` (or `null`), `"participants"` (received group MMS only: the other numbers, sender excluded) and
`"attachments":[{"id","content_type","size","name","state","has_thumb"}]` (never bytes; `state` `ready`, `pending` = still
arriving from the phone, `missing` = not available: removed on the phone, too large or over quota). An entry without
`kind` is an SMS. Webhooks `message.received|sent|failed` carry the same `kind`/`subject` and
`attachments:[{"id","content_type","size","name","state","url"}]` with `url = PUBLIC_URL/api/v1/attachments/{id}` (fetch it
with a `read` token; content never travels in the webhook). Templates get `{{attachment_count}}`.

### `GET /api/v1/device/jobs/{job_id}/attachments/{attachment_id}`

One attachment of an MMS job, for the phone that leased it. **device** (signed, empty body hash). Allowed only while the
lease is live: `403 not_leasing_device` (another phone of the account), `410 lease_expired` (not leased, or the lease ran
out), `404 not_found` (unknown job or attachment, another account's job). Rate limit 60 per minute per device.
`200`, `application/octet-stream`, the plaintext bytes: check the length and the SHA-256 against the signed manifest.

**Manifest.** For an MMS job `POST /api/v1/device/jobs/pull` adds
`"kind":"mms","subject":"..."|null,"attachments":[{"id","content_type","size","sha256","name"}]` to the signed manifest
(still compact JSON with sorted keys); each `sha256` is inside the signed body, so the bytes are bound to the server key.
`kind` absent = SMS. MMS jobs are leased only to a phone that advertises `mms_send` (heartbeat or register `caps`), with
`LEASE_MMS_S` (600 s) instead of `LEASE_S`. **Report** (`POST /api/v1/device/jobs/{job_id}/report`) takes an optional
`"mms_message_id"` (the MMSC Message-ID from `m-send-conf`, at most 128 characters, stored only as a keyed blind index,
`422 bad_mms_message_id` otherwise) and the reasons listed above.

**Capabilities.** `POST /api/v1/device/heartbeat` and `POST /api/v1/device/register` accept `"caps": ["mms_recv","mms_send"]`
(unknown values are ignored; absent = unchanged on a heartbeat; `mms_send` only while the Beta toggle is on) and
`sims[].mms_max_bytes` (the carrier's MMS size limit, 1..67108864 or `null`). `GET /api/v1/devices` shows `caps` and
`sims[].mms_max_bytes`.

**Received MMS metadata.** `POST /api/v1/device/messages` items may be `"kind":"mms"` with `"subject"` (at most 200
characters), `"participants"` (at most 20 addresses: everyone in a group MMS; the sender and duplicates are dropped),
`"mms_message_id"` and `"parts":[{"ordinal","content_type","size","name"?,"role":"content"|"thumb","thumb_of"?}]` (at most 20
parts, unique ordinals, a thumb's `thumb_of` is a content part's ordinal; text parts go in `body`, which may be empty). Bad
fields are `422 bad_kind | bad_subject | bad_participants | bad_mms_message_id | bad_parts` (the batch is all-or-nothing).
`device_msg_id` for MMS is the SHA-256 hex of `"mms-v1|" + direction + "|" + m_id` (else `"mms-v1p|" + direction + "|" + _id +
"|" + date`; vectors in `docs/test-vectors-mms.json`). When the batch holds an MMS item the answer adds
`"parts_needed":{"<device_msg_id>":[ordinals]}`: the parts still to upload. A re-upload returns the parts still missing
(resumable); a deleted (tombstoned) message is acked with `[]`; an `out` MMS whose `mms_message_id` equals one of this device's
MMS jobs is the job's own Sent copy: not stored, counted in `matched`, `[]`. A part larger than `MMS_MAX_PART_BYTES`, or beyond
`MMS_MAX_MESSAGE_BYTES` for the message, is never requested (shown as not available). A new MMS fires `message.new` and (inbound)
`message.received` at once; `message.updated` follows when its last part arrived.

**Phone contract.** The exact request bodies the Android app sends (heartbeat/register `caps` and `sims[].mms_max_bytes`, the
MMS metadata batch, part PUT and `/missing`, the MMS report with `mms_message_id` and its failure reasons) and the responses it
parses (`parts_needed`, part status codes, the MMS manifest) are pinned in `docs/test-vectors-mms.json` (`contract`), asserted on
both sides: `server/tests/mms/test_android_contract.py` and `android/.../mms/MmsContractTest.kt`. A job's `reason` is free text (at
most 200 characters), never an allow-list: the phone also reports `mms_disabled` (its Beta switch is off), `encode_failed`,
`mms_unsupported`, `invalid_job`, `mms_error_<name>` and `mms_rejected_<status>`. The phone cuts a received subject to 200
characters and sends an implausible (over 100 characters) part type as `application/octet-stream`.

### `PUT /api/v1/device/messages/{device_msg_id}/parts/{ordinal}`

Upload one part. **device** (signed: the body's SHA-256 is in the signature string, so the signature authenticates the bytes).
Raw body, at most `MMS_MAX_PART_BYTES` (checked from `Content-Length` first), length equal to the declared `size`. Rate limit 120
per minute per device (shared with `/missing`). `200 {"stored":true}` or `{"duplicate":true}` (already stored);
`404 not_found` (unknown message or ordinal); `410 deleted` (the message was deleted from the gateway: drop it);
`413 payload_too_large`; `422 size_mismatch`; `507 quota_exceeded` (the account is over `MMS_QUOTA_BYTES`: the text is kept, the
part becomes `missing`; do not retry); `403 mms_disabled`. A part that is `missing` (never requested because of
`MMS_MAX_PART_BYTES` / `MMS_MAX_MESSAGE_BYTES` or MMS off, refused for quota, or reported gone) is final: an upload of it
answers `200 {"duplicate":true}` and stores nothing, so those caps cannot be bypassed. The quota check is serialised per
account (concurrent uploads cannot overshoot it).

### `PUT /api/v1/device/messages/{device_msg_id}/parts/{ordinal}/missing`

The provider part is gone (deleted on the phone): the part becomes `missing` ("not available"). **device** (signed, empty body).
`200 {"missing":true}` (or `{"duplicate":true}` when it was already stored); `404`, `410` as above.

## Notes for client implementers

- **Signed path.** The server signs Werkzeug's `request.full_path`: the **path** is percent-**decoded** but the **query
  string is not** (a request for `/a%20b?x=%20y&z=1` is signed as `/a b?x=%20y&z=1`), a trailing `?` is stripped, and any
  `SCRIPT_NAME` prefix is ignored. A `server_url` that has a sub-path (`https://host/sms`) or encoded characters in the path
  will therefore fail verification; serve the API at the root of its own host and sign the path after decoding. No device
  route currently takes a query string, so in practice the signed path is the plain decoded path.
- **Clock skew.** Requests must be within 300 s of server time. Clients may correct their clock offset from the response
  `Date` header of any call (a `401` included) and retry once.
- **Unregistered repair.** If the server marked the device `unregistered`, every endpoint except
  `PUT /api/v1/device/fcm-token` answers `401`. A client that gets `401` on heartbeat should compare its current FCM token with
  the one it last registered, push it with `PUT /api/v1/device/fcm-token`, then retry the heartbeat.
- **Token refresh is the client's job.** Firebase never calls `onNewToken` for a *named* `FirebaseApp` (the Android app uses
  one). The client must compare its current FCM token with the last registered one on every start and heartbeat, and push
  the new one itself.

## Number uniqueness: one account per phone number

Task 74b (the operator's design for the review findings H2/M1). A phone number is registered on **one account at a time**:
first registration wins. A number is held by an account when one of its non-revoked devices reports it as a SIM number, or it
is the account mobile field; a phone (its `hardware_id`) is held by an account while one of its devices with that id is not
revoked. Every write that adds a number checks it inside its own transaction, serialised on a lock row, so two concurrent
writers cannot both win (SQLite, PostgreSQL and MariaDB):

| Where | When another account holds the number | Answer |
|---|---|---|
| [`POST /api/v1/device/register`](#post-apiv1deviceregister) (new device or re-pair) | refused, nothing written, code not spent | `409 number_registered_elsewhere` + `message` |
| [`POST /api/v1/device/heartbeat`](#post-apiv1deviceheartbeat) `sims` | that SIM is stored without its number | `200`, `sims_withheld` |
| [`PUT /api/v1/account/mobile`](#put-apiv1accountmobile) | refused, nothing written | `409 number_registered_elsewhere` + `message` |

The answer is the same whoever holds the number and says nothing about them. Removing the device on the holding account (or
the phone unpairing itself, which revokes it) frees the number at once. Phone sign-in therefore matches at most one account by
construction; data written before this rule can still hold one number on two accounts, and zero or several matches stay a
no-match (phantom).

Every refusal is written to the **admin audit log** (Settings, Audit log; filter `device.number_conflict`): actor = the
account that tried, target = the holding device (`device`, or `account` when the number is the holder's mobile field), detail
`holding_account=<id> source=pairing|heartbeat|mobile via=sim|mobile|hardware notice=queued|none|rate_limited`. Ids only: never the
number, a name or message content. The server log gets a `WARNING number conflict: attempting_account=<id8>
holding_account=<id8> source=... via=...`. A heartbeat repeats its SIM list every interval, so a heartbeat conflict is audited
once per 24 h per pair of accounts (later repeats are an INFO line).

The holding account's devices get the `alerts` entry (Devices page), and its **active** devices a `notice` doorbell
(`kind: number_conflict`) at most once per 24 h per (holding account, attempting account); the phone shows "Someone tried to
register your phone number on another account on <server>. If this was you, remove this device from your account first."

Limits: carriers often hide the number from the phone, and nothing verifies the number a phone reports. The rule is the
control: a number reported first stays with its account, and every later attempt is visible to the administrator.

## Doorbell (FCM push)

The server wakes the phone with an FCM **data** message of exactly two keys, `p` and `i`, both base64. Nothing readable
travels through Google.

- Cipher: AES-256-GCM with the 32-byte `push_key` from registration, no associated data.
- `i`: the 12-byte IV, `HMAC-SHA256(push_key, push_id)[:12]`. Because the IV is derived from the `push_id` carried inside,
  a client must check that the decrypted `push_id` hashes to `i` (reject otherwise) and may reject repeated `push_id`s.
- `p`: ciphertext plus 16-byte tag over a fixed 512-byte plaintext: 2-byte big-endian length `n`, then `n` bytes of compact
  JSON, then zero padding to 512 bytes (padding must be all zeros).
- JSON: `{"v":1,"type":"send"|"sync"|"ping"|"contacts"|"contacts_apply"|"unpair"|"auth"|"auth_resolved"|"notice","server_url":"<PUBLIC_URL>","push_id":"...","challenge_key":"<b64>"}`.
  `challenge_key` is 16 bytes in base64, `HMAC-SHA256(push_key, "smsgw/doorbell/challenge_key/v1\0" + push_id)[:16]`:
  every field is fixed for a given `push_id`, so a retried doorbell (same `push_id`, same IV) is byte-identical and the
  IV never seals two different plaintexts. Clients must not rely on its value.
  `send`: pull jobs (`push_id` is the job id). `sync`: upload unsynced messages. `ping`: send a heartbeat now
  (probe). `contacts`: upload the contacts snapshot with `POST /api/v1/device/contacts` (only if the user enabled
  Contacts sync; `push_id` is a random id; also rung periodically by the server, `CONTACTS_REFRESH_S`). `contacts_apply`: fetch and apply the contact changes made in the web app
  (`GET /api/v1/device/contacts/changes`, then report with `POST .../changes/result`; `push_id` is a random id). `unpair`: the owner removed this phone from the server; wipe the local
  pairing (no server call is needed or possible: the row is gone). `auth`: a [phone sign-in](#phone-sign-in) request; it
  also carries `rid`, `ts`, `aid`, `n`, `st`, `exp`, `m` (see [The `auth` doorbell](#the-auth-doorbell)). `auth_resolved`
  (also carries `rid`): that request was decided elsewhere, cancelled or expired; remove its notification. `notice`
  (Task 74b; `push_id` `notice-<32 hex>`): information for the user, nothing to fetch; it also carries `kind` and `ts` (Unix
  seconds). `kind` `number_conflict`: someone on this server tried to register this phone's number (or this phone) on another
  account; it carries nothing about that account. Unknown `kind` values must be ignored. Unknown `type`
  values must be ignored (`v` is the format version).

Python reference: `server/smsgw/crypto/doorbell.py` (`open_doorbell`). Test vectors: `docs/test-vectors.json` (types `send`...) `docs/test-vectors-contacts.json` (type `contacts`), `docs/test-vectors-contacts-apply.json` (type `contacts_apply`, plus sample request and response bodies of the change protocol), `docs/test-vectors-unpair.json` (type `unpair`), `docs/test-vectors-notice.json` (type `notice`) and `docs/test-vectors-phone-auth.json` (types `auth` and `auth_resolved`, the signed decision, the lookup index and sample bodies).

## Webhook format and verification

For each matching event the server `POST`s JSON to the webhook URL (timeout 10 s) with headers:

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `X-Signature` | `sha256=<hex HMAC-SHA256 of the raw request body, keyed with the webhook secret (whsec_...)>` |
| `X-Webhook-Event` | event name (`message.received`, ..., or `webhook.test`) |
| `X-Webhook-Delivery` | delivery id, identical on every retry of the same delivery (use it to deduplicate) |
| `User-Agent` | `smsgateway-webhook/1` |

Default body (a webhook with a `template` receives the rendered template instead):

```json
{"id": "<delivery id>", "event": "message.received", "created_ts": 1798070000,
 "device": {"id": "...", "name": "Pixel 8"},
 "sim": {"subscription_id": 1, "number": "+61412345678"},
 "message": {"direction": "in", "from": "+61400000001", "to": "+61412345678", "text": "hi",
             "ts_ms": 1798070000000, "id": "..."}}
```

`device.offline` has no `message`. MMS adds `message.kind`, `message.subject` and `message.attachments` (metadata and a `url`,
never content; see [MMS](#mms-picture-messages)). For outbound events (`message.sent|delivered|failed`) `message.from` is the SIM number
and `message.to` the recipient; `ts_ms` is the job's last update time (second resolution).

Delivery succeeds on any 2xx. Otherwise it is retried: 6 attempts, waiting 10 s, 1 min, 5 min, 15 min, 30 min between them,
then `failed`. Delivery is at-least-once, so handle duplicates by `X-Webhook-Delivery`. There is **no timestamp in the signature**: a captured
request could be replayed to your endpoint; deduplicate on the delivery id if that matters.

Always verify against the **raw body bytes**, not re-serialised JSON, and compare in constant time.

Python:

```python
import hashlib, hmac

def verify(secret: str, raw_body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")
```

Node:

```js
const crypto = require("crypto");

function verify(secret, rawBody /* Buffer */, header) {
  const expected = Buffer.from("sha256=" + crypto.createHmac("sha256", secret).update(rawBody).digest("hex"));
  const got = Buffer.from(header || "");
  return got.length === expected.length && crypto.timingSafeEqual(got, expected);
}
```

*Conversations page live updates (Task 61).* The page follows `message.new`, `message.updated`, `job.updated`, `message.deleted`,
`conversation.updated`, `contacts.synced`, `contacts.changed` and `resync` with no reload: events are debounced (300 ms, at least
every 2 s during a burst) into one re-read of the list and of the open thread's newest page, merged by id (no duplicate bubbles).
The conversation that is open is marked read at once (no badge flashes up). A refresh never moves a reader who scrolled up: a
"New messages" icon button offers the jump, and a thread at the bottom stays pinned. While a context menu, a delete confirm or a
drag is open the redraw waits until it closes, and focus is kept on the same control after a redraw. The 5 s safety poll
(15 s / 60 s intervals, Task 50) still covers a broken stream.
