# Phone-approved sign-in (web app and browser extensions) — Design

Status: draft for review. Date: 2026-12-25. Branch: `feature/phase1`. Documentation only; no product code is changed by this spec.
Adds to `2026-12-24-sms-gateway-design.md` §7 (accounts, extensions) and §8 (security), on the user's request:
*"can you add auth via the app.... allow webapp signing to enter email or mobile number. check against local users and push an auth
message to the app on the phone to verify access. add option in settings on the webapp (admin) to enable the app auth and refactor
login to show tab (default) for phone auth when enabled. task a sub agent to auth browser extensions in the same way."*

The model is **push approval with number matching**, as in Microsoft Authenticator and Google prompts. The browser shows a 2-digit
number. The paired gateway phone shows a notification. The person opens it, unlocks with fingerprint, face or screen lock, picks the
same number from three choices and approves. The browser is then signed in, or for an extension, it gets an API token.

Fixed context (from the existing design and code; not reopened here):
- Roles are disjoint (`docs/api.md`): administrators own no phones and cannot use user features. Admin sign-in stays password + TOTP.
- The doorbell is a constant-size AES-256-GCM FCM data message that carries no content (`crypto/doorbell.py`, 512-byte plaintext).
  Phones fetch everything over TLS with signed device requests (`deviceauth.py`).
- Local username/password sign-in can never be turned off (`authconfig.py`). Phone sign-in is an addition, never a replacement.
- Rate limits and live state are in-process behind interfaces, and the server is tested on a single replica (§14a).
- The Content-Security-Policy is not touched. The new login code is same-origin static JS like `login.js`, with no inline script
  and no new origins.

---

## 1. Decisions in one table

| # | Question | Decision |
|---|---|---|
| D1 | Identifier | **Email or mobile number** (one text field). The server decides which: contains `@` means email, otherwise the value is parsed as a phone number with `DEFAULT_REGION`. Username is **not** accepted in the MVP (Q6). |
| D2 | Which accounts | **Local user accounts only**: `role=user`, `status=active`, a password set (`password_hash` not null). Admins, pending, invited, disabled, rejected and Google-linked accounts take the "phantom" path (D6) and never ring anything. |
| D3 | Google/Firebase mode | **Out of scope for the MVP.** On a server with Google sign-in, phone sign-in still works for local accounts. Google-linked accounts (`external_id` set, no password) are never matched, because their identity belongs to Google and Account security is `404 not_applicable` for them today. |
| D4 | Source of the mobile number | New optional **`accounts.mobile`**: E.164, normalised with `DEFAULT_REGION`, **envelope-encrypted** (`mobile_enc`) and found through an HMAC **blind index** (`mobile_bidx`, unique). The user sets it on Account security after re-authenticating. Paired phones' SIM numbers **do not count**: the OS often cannot report them, they change with eSIM swaps, and a phone may carry someone else's SIM. |
| D5 | Email | The existing `accounts.email_norm` (unique). It is matched whether or not it is verified, because a user who sets an address that is not theirs gains nothing: approval still needs *their own* phone (§7). Emails stay stored as today. Encrypting `email` is out of scope here. |
| D6 | Enumeration | `start` always answers `200` with the **same shape and the same work**. When nothing matches, a *phantom* request is stored (`account_id` NULL) and it can only ever end as `expired`. The FCM ring runs on a background executor, never inside the request, so the response time does not show whether a phone exists. The browser never learns why nothing arrived. |
| D7 | Number matching | The server picks the number (10-99) and two decoys at random. The browser shows the number. The phone shows three large choices in random order. A wrong pick **denies** the request (it counts as a denial for D9). |
| D8 | Lifetime | A request is pending for **120 s**, single use. There is **one active request per account**: a new `start` for the same account supersedes the older one, which becomes `superseded`. The browser can cancel and the phone can deny. After approval, `complete` must follow within **60 s**. |
| D9 | MFA-fatigue caps | Per account: at most **10 rings per rolling hour** (starts plus resends). After that, starts become phantoms until the hour passes. **3 denials** (deny, wrong number, "It wasn't me") within an hour suspend phone sign-in for that account for **1 h**, write an audit entry and send an email when SMTP is configured. Password sign-in is never affected. |
| D10 | Rate limits | `start`: 10/min and 60/h per client IP, plus 5 per 15 min per identifier (the key is the HMAC of the normalised identifier, so raw emails are never held in memory). Status poll: 60/min per request and 240/min per IP. Resend: a 30 s cooldown and at most 3 rings per request. Server-wide: at most 500 pending requests, then `429` for everyone (this says nothing about any account). |
| D11 | Binding to this browser | `start` returns a 256-bit `poll_secret`, kept only in page/extension memory and sent in the `X-Login-Secret` header, **never in a URL**. For `client=web`, `start` also sets a `__Host-smsgw_plogin` cookie (HttpOnly, `SameSite=Strict`, 180 s). `complete` needs **both**. The server stores only SHA-256 hashes of both values. |
| D12 | Push | New doorbell types **`auth`** and **`auth_resolved`**. The payload adds only `rid` (the request id) to the usual fields. `push_id` is a **fresh random id per ring** (the M3 finding). The phone shows nothing until a signed `GET /api/v1/device/auth/{rid}` confirms that a pending request targets this device. |
| D13 | User presence on the phone | Approval is signed with a second, **user-authentication-bound Keystore key** (the *approval key*). Each use needs `BiometricPrompt` with `BIOMETRIC_STRONG or DEVICE_CREDENTIAL`. A phone **without a screen lock cannot approve** (it can still deny). Requires Android 11+ (API 30) for per-use device-credential keys. Older phones do not advertise the capability. |
| D14 | 2FA | An approval **satisfies TOTP**, with no setting. The approval key gives possession (Keystore, non-exportable), and the per-use unlock gives knowledge or inherence. That is two factors, the same strength as password + TOTP. Re-authenticating actions on Account security still ask for password + code (unchanged). |
| D15 | Live updates to the waiting browser | **Polling only**, every 2 s (`GET .../status`). There is no SSE. The login page is anonymous, and an anonymous stream would let anyone hold waitress threads and the 16-stream server cap (`SSE_MAX_STREAMS`). The pairing panel's poll path (Task 50) already shows that polling alone is reliable. An SSE upgrade is listed as later. |
| D16 | Extension result | `complete` with `client=extension` issues an **API token** (scopes `send`+`read`, label `Browser extension (<label>)`), returned once. It can be revoked under API tokens, and the extension can revoke it itself with the new `DELETE /api/v1/tokens/current`. Manual token entry stays in the options page as the fallback. |
| D17 | Extension waiting UI | The popup opens a **sign-in tab** (`src/signin.html`) that does the whole flow. MV3 popups close on blur, and Firefox closes the popup when the host-permission prompt opens. A tab survives both. Background alarms are not used: Chrome's minimum period is 30 s and they cannot keep a popup alive. |
| D18 | Admin setting | `phone_signin_enabled` in the existing `auth_settings` JSON (env default `PHONE_SIGNIN_ENABLED=false`). It is edited under Settings, Authentication, new wizard step 6. Enabling it needs FCM to be configured (`422 push_not_configured`). The page shows counts only. |
| D19 | Login page | When enabled: a `tablist` with **Phone** (selected by default) and **Password**. Password is always available. When disabled, the page is exactly as today. |
| D20 | Phone-side opt-in | The app setting **"Approve sign-ins on this phone"** is off by default. Turning it on creates and registers the approval key, then the app advertises the heartbeat cap `phone_auth`. The server rings only active devices with that cap and a registered approval key (at most 5 per account). |
| D21 | Several phones | All capable phones ring. **The first decision wins** (a compare-and-swap on `status='pending'`). The others get an `auth_resolved` ring and cancel the notification. Opening a stale request shows "Already answered". |
| D22 | Out of scope | "Remember this browser", GeoIP location, passkeys/WebAuthn, phone sign-in for Google-linked accounts, password reset by phone, and admin phone sign-in. |
| D23 | Migration | **`0016_phone_signin`** (0015 is MMS). The controller re-chains `down_revision` on merge, as in MMS D19. |

---

## 2. Flow

```
browser (login page / extension tab)            server                                 phone(s) with cap phone_auth
 1 POST /auth/phone/start {identifier,client} ─► normalise, look up, insert row
   ◄─ {request_id, number_to_match, expires_in, poll_secret} (+cookie for web)
                                                 2 executor: ring `auth` {rid} ───────► FCM data msg (encrypted, 512 B)
 3 shows "47", countdown, polls status            ◄─ GET /device/auth/{rid} (signed) ──── 4 confirm pending + target, then notify
                                                                                         5 user taps, unlocks (BiometricPrompt),
                                                 ◄─ POST /device/auth/{rid}/decision ──── picks 47, approval-key signature
                                                 6 CAS pending->approved, ring `auth_resolved` to the other phones
 7 GET .../status -> approved
 8 POST .../complete (secret + cookie) ─────────► CAS approved->completed
   ◄─ session cookie + csrf (web) | API token (extension)
```

### 2.1 Identifier handling (`phoneauth.py`, new)

1. Trim the value and limit it to 254 characters. If it contains `@`, apply `normalise_email` (from `mail.py`) and look up `email_norm`.
   Otherwise parse it with `phonenumbers` and `DEFAULT_REGION`. It must be a valid E.164 number (else `identifier=invalid`),
   and the lookup uses `mobile_bidx = HMAC-SHA256(K_mobile, e164)`, where `K_mobile = HKDF(master_key, "smsgw|mobile-bidx")`. That
   key is server-wide, not per account, because sign-in must find the account before knowing it.
2. **Syntactically invalid input** is the only case that gives a different answer (`422 invalid_identifier`). It depends only on the
   string itself and says nothing about accounts.
3. **Eligibility** (D2): the account is a user, active and local, phone sign-in is not suspended, the account is under the hourly ring
   cap, and it has at least one *ringable* device (active, owner active, not blocked, FCM token and push key present, cap `phone_auth`,
   `approval_pubkey` set). If any check fails, the request becomes a phantom. The browser cannot tell a phantom from a real request.
4. The rate-limit buckets are checked **before** the lookup, so a bucket refusal is the same for every identifier.

### 2.2 What the person sees on the web when nothing arrives

The waiting panel always shows a hint, from the first second:
"No notification? Open the SMS Gateway app on your phone. Phone sign-in must be turned on in the app (Settings, Approve sign-ins), and
your email or mobile number must be saved under Account security. Or use your password."
When the request expires: "The request expired without an answer." The page then offers **Try again** and **Use password**. It never
says "no such account" or "no phone". This covers accounts with no paired phone: the clear message is the hint itself, written for
every case (Q5).

### 2.3 States

`pending → approved → completed`. Also `pending → denied` (reason `declined | wrong_number | not_me`), `pending → expired`,
`pending → cancelled` (by the browser) and `pending → superseded` (a newer start for the same account). `approved → expired` happens
when `complete` does not arrive within 60 s. Every transition is a conditional `UPDATE ... WHERE status=<from>`, so racing phones, a
browser cancel and a late approval have exactly one winner. Terminal rows are purged 24 h after creation by the scheduler sweep, the
same pattern as pairing-code expiry.

---

## 3. API (to be added to `docs/api.md`, new section "Phone sign-in", with `### \`METHOD /path\`` headings for `test_api_docs.py`)

All bodies are JSON. Errors follow the house `{"error": ...}` form. Every endpoint below is `Cache-Control: no-store`.

### 3.1 Public (browser and extension)

**`GET /api/v1/auth/methods`** — **public.** `200 {"password": true, "google": <bool>, "phone": <bool>}`. It describes the server's
settings, nothing per account. The extension's sign-in tab uses it, and the login page gets the same flags from the template.

**`POST /api/v1/auth/phone/start`** — **public**, no CSRF (there is no session yet; see the threat model for login CSRF). Body
`{"identifier": "<email or number>", "client": "web"|"extension", "label"?: "<extension only, 1-40 chars [A-Za-z0-9 ._()-]>"}`.
- `200 {"request_id": "<22-char base64url, 128-bit>", "number_to_match": 47, "expires_in": 120, "poll_secret": "<43-char base64url>",
  "poll_interval_ms": 2000}`, the same for phantoms. For `client=web` it also sets `__Host-smsgw_plogin` (over a plain-http
  `PUBLIC_URL`: `smsgw_plogin`, the same naming rule as the invite claim cookie).
- `404 {"error":"phone_signin_disabled"}` when the admin setting is off (a server-wide fact). `409 setup_required` when there is no
  admin. `422 invalid_identifier | bad_client | bad_label`. `429 rate_limited` + `Retry-After`.
- A `label` sent with `client=web` is `422 bad_label`. Labels are shown on the phone, so free text from a web page is refused
  (phishing text such as "Approve to get your parcel").

**`GET /api/v1/auth/phone/{request_id}/status`** — **public**, header `X-Login-Secret: <poll_secret>`. `200 {"status":
"pending"|"approved"|"denied"|"expired"|"cancelled"|"superseded"|"completed", "expires_in": <s>, "resend_in": <s, 0 = allowed>}`.
`denied` carries no reason, because the browser of an attacker must not learn "wrong number" versus "not me". A wrong secret or an
unknown id gives the same `404 {"error":"not_found"}`.

**`POST /api/v1/auth/phone/{request_id}/resend`** — header as above. Rings the targeted phones again, each ring with a new `push_id`.
`200 {"resend_in": 30}`. `429` while the cooldown runs or after 3 rings. `409 not_pending`. Phantoms answer the same `200`.

**`POST /api/v1/auth/phone/{request_id}/cancel`** — header as above (plus the cookie for web). `200 {"ok": true}`. The phones get
`auth_resolved`. It is idempotent on terminal states.

**`POST /api/v1/auth/phone/{request_id}/complete`** — header `X-Login-Secret`, `Content-Type: application/json` required (`415`
otherwise, which forces a CORS preflight for any cross-site caller), and for `client=web` the binding cookie (`403 binding_mismatch`
without it). Atomically sets `approved → completed`.
- web: `200 {"account": {...}, "csrf_token": "..."}` plus the session cookie, exactly as a successful password login
  (`start_session`). The session records `session["amr"] = "phone"` for later display. Nothing gates on it.
- extension: `200 {"token": "smsgw_...", "token_id": "...", "scopes": ["read","send"], "label": "Browser extension (Chrome on Linux)"}`.
  The token is shown only here. Body option `{"replaces_token": "smsgw_..."}`: when it verifies and belongs to the same account, that
  old token is revoked in the same transaction, so re-signing in does not pile up tokens. At most 10 live extension tokens per
  account: the oldest is revoked first and audited.
- `409 not_approved` (pending, denied, expired, ...), `410 expired` (approved more than 60 s ago), `404` for a wrong secret or an
  unknown id. Rate limit: 10/min per IP.

**`DELETE /api/v1/tokens/current`** — **token** auth. Revokes the bearer token itself (extension "Sign out"). `200 {"ok": true}`.

### 3.2 Device (signed, see "Signing device requests")

**`PUT /api/v1/device/approval-key`** — body `{"approval_pubkey": "<SPKI PEM, EC P-256>", "proof": "<b64 ECDSA by the new key over
smsgw-approval-key-v1|<device_id>|<sha256_hex(SPKI DER)>>"}`. `200 {"ok": true}`. `DELETE` with the same path removes the key, and the
device stops being ringable. 10/hour per device. Audited `device.approval_key.set|clear` (device id only).

**`GET /api/v1/device/auth/pending`** — the pending requests that target this device (normally 0 or 1): `200 {"requests": [<view>]}`.
The app calls it when it opens or resumes. This covers a missed or blocked notification.

**`GET /api/v1/device/auth/{request_id}`** — `200` view. It is `404` unless the request belongs to this device's account **and**
this device is in its target list. Phantoms are never visible. The view:
`{"request_id", "status", "client": "web"|"extension", "label"|null, "requester": {"ip": "203.0.113.7", "ua": "Chrome on Linux"},
"created_ts", "expires_ts", "choices": [23, 47, 81], "server": "sms.example.com", "account": {"display": "ph…@aspedia.net"}}`.
`ua` is the browser family + OS summary that `live.py` already logs, never the raw header. There is no location: the server has no
GeoIP and shows only what it knows.

**`POST /api/v1/device/auth/{request_id}/decision`** — body `{"decision": "approve", "chosen_number": 47, "approval_sig": "<b64>"}` or
`{"decision": "deny", "reason": "declined"|"not_me"}`. The request signature (device key) authenticates the device. For approve,
`approval_sig` is ECDSA-SHA256 by the **approval key** over
`smsgw-phone-auth-v1|<server host>|<request_id>|<device_id>|approve|<chosen_number>`.
- `200 {"status": "approved"}` | `{"status": "denied"}` (a wrong number answers `denied`, and the phone shows "That was not the number
  shown in your browser. The sign-in was refused.").
- `409 {"error":"already_decided"|"expired"}`, `404` (not targeted), `422 bad_decision | bad_signature | no_approval_key`.
- 30/min per device.

### 3.3 Account (session)

**`GET /api/v1/account/mobile`** — `200 {"mobile": "+61412345678"|null, "phone_signin": {"enabled": <server setting>,
"approving_devices": [{"id","name"}]}}`.

**`PUT /api/v1/account/mobile`** — body `{"mobile", "password", "code"?|"recovery_code"?}` (the same re-authentication and shared
lockout as the email change). `200 {"mobile"}`. `409 mobile_in_use` (5/hour per account limits number probing). `422 invalid`.
`DELETE` (same re-auth body) clears it. Audited `account.mobile.set|clear` with no number.

### 3.4 Admin (session, admin)

`GET/PUT /api/v1/admin/auth` gain `phone_signin_enabled` (bool). The GET also gains `phone_signin_ready` (`fcm` configured) and
`phone_signin_counts: {"users_with_mobile", "users_with_email", "users_with_approving_phone"}` (counts only, never who). PUT
`{"phone_signin_enabled": true}` without FCM is `422 push_not_configured`. Field names are audited as today. `GET
/api/v1/admin/setup-status` gets an optional item `phone_signin`.

### 3.5 Doorbell

The doorbell type list becomes `send|sync|ping|contacts|contacts_apply|unpair|auth|auth_resolved` (`DOORBELL_TYPES`, the `RingType`
Literal and `docs/api.md`). The JSON adds one key, `"rid": "<request id>"`, for these two types only. With a 22-character `rid` the
payload still fits the 512-byte padding easily. `push_id` is `secrets.token_urlsafe(16)` **per ring**, so a resend is a new push_id
and old apps never dedupe it away. Old apps ignore unknown types (already the rule). Vectors: `docs/test-vectors-phone-auth.json`.

---

## 4. Web design

### 4.1 Login page (`login.html`, `login.js`, new DOM-free `phoneflow.js` + `phonesteps` UI glue)

- **Disabled** (setting off): the page is exactly as today.
- **Enabled**: the server renders `data-phone="1"`. Markup order:
  `<div role="tablist" aria-label="Sign-in method" hidden>` with two `role="tab"` buttons built with the existing `SG.tabButton`
  (`proxytabs.js`): **Phone** (`aria-selected="true"`, `aria-controls="panel-phone"`) and **Password**. Then two `role="tabpanel"`
  sections. Arrow Left/Right/Home/End move between the tabs (roving `tabindex`), Enter/Space activates one, and focus moves into the
  panel's first field. A tab is named by its visible word, so the icon lint's `NON_ICON_ROLES` already covers it.
- **No JS**: the page needs JS today (the forms submit through `fetch`), so nothing gets worse. The tablist starts `hidden` and the
  phone panel starts `hidden`. JS unhides the tablist and selects Phone, so a no-JS or broken-JS user sees the password form, as
  today.
- **Phone panel**: label "Email or mobile number" (`autocomplete="username"`, `inputmode="email"`, so a password manager may fill
  it). The primary button "Send to my phone" (icon `smartphone` + word). Below it, a muted line: "Administrators sign in with a password."
- **Waiting state** (it replaces the form inside the same panel, and focus moves to its heading):
  - "Open the notification on your phone and choose this number:" followed by the number in a very large type
    (`<p class="match-number" aria-label="Number to match: 47">47</p>`).
  - A countdown "Expires in 1:47". The text updates every second but is **not** in a live region. A separate
    `role="status"` announces only "30 seconds left" and the final outcome.
  - **Resend to my phone** (disabled during the cooldown, showing "Resend in 23 s"). **Cancel** (icon `x`). The §2.2 hint.
    **Use password instead** (cancels the request and moves to the Password tab; the identifier is not copied, because the
    password form takes a username).
- **Outcomes**: `approved` → `complete` → `done()` (the same redirect as `login.js`). `denied` → "The sign-in was refused on your
  phone." plus Try again. `expired` → §2.2. `superseded` → "A newer sign-in request replaced this one." `429` → "Too many attempts.
  Try again in N minutes, or use your password." Network errors keep polling with backoff (2 s, 4 s, 8 s, capped at 10 s) until expiry.
- **Google button**: stays **below both panels**, outside the tablist ("or sign in with Google"), and works the same in both tabs.
- **Mobile layout**: the tabs are a full-width two-column segmented control at ≥ 44 px height. The number is `clamp(3rem, 18vw, 5rem)`.
  Buttons wrap under 360 px.
- **Icon-lint allow-list entries** (`test_icon_lint.py`, group 2 "single-action / second-step"): `phone-submit` ("primary submit of the
  phone sign-in form"), `phone-resend` ("the one action of the phone-waiting panel"), `phone-retry` ("restart after an expired or
  refused request"), `mobile-save` (group 3, "changes a sign-in identifier"), `phone-signin-save` (group 5, "Authentication wizard
  step 6"). `phone-cancel` and `phone-use-password` stay icon-only.
- `phoneflow.js` is DOM-free like `loginflow.js` (it takes `env.api`, `env.ui`, `env.timers`), so all states run under node.

### 4.2 Account security page (`security.html`)

New card **"Phone sign-in"**. It is shown when the server setting is on, or when the account already has a mobile number:
- The mobile number field, plus Save and Remove. Both need password + code, the same panel as the email change.
- "Phones that can approve sign-ins": the device names, or "None yet. In the app, open Settings and turn on *Approve sign-ins on this
  phone*."
- One line on what the browser shows and that the person must pick the same number.

### 4.3 Admin: Settings, Authentication, step 6 "Phone sign-in" (optional)

- The toggle "Allow users to sign in by approving on their phone" with Save (`phone-signin-save`).
- Preconditions, each with a green/red mark: **Push messaging configured** (link to the FCM page; the toggle is disabled until it is
  ready); **Email (SMTP)** is not required, but without it lockout warnings cannot be emailed (shown as optional).
- Counts: "N users have a mobile number, M have an email address, K have a phone that can approve." Never names.
- Text: phone sign-in applies to user accounts only, administrators keep password + two-factor, and password sign-in stays on.
- The Overview card list gets an optional **Phone sign-in** item (`setup_indicators.js`), blue when off and green when on and ready.

---

## 5. Android design

### 5.1 Pieces

| Piece | Where | Notes |
|---|---|---|
| Doorbell types | `DoorbellProcessor` gains `requestAuth(rid)` and `resolveAuth(rid)` in `DoorbellActions` | `rid` must match `^[A-Za-z0-9_-]{16,43}$` or the ring is dropped (`doorbell_bad_rid`). Dedupe stays on `push_id` (unique per ring), and notifications dedupe on `rid` (one notification per request, tag = `rid`). |
| Ring validation (M3) | `AuthFetchWorker` (expedited WorkManager, network required) | Signed `GET /device/auth/{rid}`. It notifies **only** when the answer is `pending`, `expires_ts` is in the future, `request_id == rid` and `server` matches the paired host. Any 404/409 means silent drop + counter. A forged or replayed ring therefore never shows UI. |
| Notification | New channel `signin_requests`, "Sign-in requests", `IMPORTANCE_HIGH` (heads-up), category `CATEGORY_STATUS`, no sound beyond the channel default | Title "Sign-in request". Text "Tap to review a sign-in to sms.example.com". No IP, number or account on the lock screen (`VISIBILITY_PRIVATE` with a public version "Sign-in request"). `setTimeoutAfter(expires)`. Content intent → `ApprovalActivity`. One action, **Deny** (no unlock needed to refuse). There is no Approve action: approving needs the number choice and an unlock. |
| No full-screen intent | — | `USE_FULL_SCREEN_INTENT` is limited to calling/alarm apps on Android 14+, and starting activities from the background is blocked. A heads-up notification + app-open fallback is the reliable route. |
| `ApprovalActivity` | Compose, `ApprovalViewModel` (pure, JVM-tested) | It shows: server host, the masked account, "Web browser" or "Browser extension (Chrome on Linux)", IP, browser summary and the time ("2 minutes ago"). The question "Which number does your browser show?" with **three large number buttons** (text, ≥ 72 dp). Under them **Deny** and **It wasn't me**. A live countdown, and on expiry "This request expired". |
| User presence | `BiometricPrompt`, `BIOMETRIC_STRONG or DEVICE_CREDENTIAL`, `CryptoObject(Signature)` from the approval key | Tapping a number opens the prompt. The `Signature` is initialised for the approval key and only works after the unlock (Keystore enforced). On success the app signs the canonical string (§3.2) and posts the decision. On cancel nothing is sent, and the request stays pending. |
| Approval key | `ApprovalKeyStore`, alias `gw-approval`, EC P-256, `setUserAuthenticationRequired(true)`, `setUserAuthenticationParameters(0, AUTH_BIOMETRIC_STRONG or AUTH_DEVICE_CREDENTIAL)`, `setInvalidatedByBiometricEnrollment(true)`, StrongBox when available | It is created when the user turns the setting on, after one prompt, and registered with `PUT /device/approval-key`. On `KeyPermanentlyInvalidatedException` (a new fingerprint, or the lock removed) the app clears the key, stops advertising `phone_auth`, calls `DELETE /device/approval-key` and shows "Turn sign-in approval on again". It is wiped with the pairing (`PairingDataWiper`). |
| Setting | Settings page row "Approve sign-ins on this phone" (default **off**) | Turning it on needs Android 11+ and `KeyguardManager.isDeviceSecure`. Without a screen lock the row explains "Set a screen lock first" and links to the security settings. The heartbeat `caps` gets `phone_auth` only while the setting is on and the key is registered. |
| Setup checklist | `Checklist.kt` | Notifications (Android 13+) is **already a row**. Its rationale text adds "and to show sign-in requests". There is a new optional row "Screen lock" (only while the setting is on): Ok / Needs action. Without notification permission, requests still appear when the app is opened (`GET /device/auth/pending` on resume), and the web hint covers it. |
| `auth_resolved` | `NotificationManager.cancel(tag=rid)` and finish the activity if it shows that `rid` | The activity also re-checks the status on resume and after each failed post. |
| Offline phone | — | Nothing arrives, the browser expires at 120 s, and a later app open finds nothing pending. A decision post that fails on the network is retried while the activity is open, never after expiry. |
| Multiple phones | — | Each phone decides independently. A `409 already_decided` shows "Already answered on another phone". |
| Device removed | unchanged | An unpair wipes the approval key with everything else. `device_unknown/revoked` handling is unchanged. |
| Logs | `GwAuth` tag | Only `rid` first 6 chars, outcome and error class. Never the number, IP, account or server host. `LogHygieneTest` gets the new tag. |

Android buttons: there is no icon-only lint in the app (the rule is the web one). The approval screen uses **icon + text** for Deny
and It wasn't me, and the number buttons are the numbers themselves. A security decision on a small screen needs words.

### 5.2 JVM tests (no device)

`DoorbellProcessorTest` (auth/auth_resolved accepted, bad rid dropped, wrong server dropped, unique push_id not deduped);
`AuthFetchWorker` logic with a fake API (pending → notify; 404/expired/mismatched rid/server → no notify); `ApprovalViewModel`
states (loading, choose, prompting, sending, approved, denied, wrong number, already decided, expired, offline retry);
canonical-string builder against the vectors; `ApprovalKeyStore` with a fake Keystore (invalidation → cap removed + DELETE call);
notification builder (public version has no PII, tag = rid, timeout); checklist row rules; heartbeat caps include `phone_auth` only
when it is on and registered; `PairingDataWiper` clears the approval key.

### 5.3 Needs the S25 (Android 15, Samsung)

The data-only high-priority `auth` FCM in Doze, app swiped away, and "Deep sleeping apps"; heads-up display; BiometricPrompt with
fingerprint and with PIN fallback; key invalidation after enrolling a new fingerprint; behaviour with POST_NOTIFICATIONS denied;
the lock-screen redaction; the end-to-end time from start to notification (target < 5 s on Wi-Fi and on mobile data).

---

## 6. Browser extension design (implementer E)

- **Popup**: when no token is stored, the popup shows one primary action, **Sign in with your phone**, which opens
  `src/signin.html` in a new tab (`tabs.create`), and a small link "Use an API token instead" (the options page). Once signed in, the
  popup is as today.
- **Sign-in tab** (`signin.html` + `signin.js`, logic in DOM-free `signinflow.js`):
  1. Server host field (prefilled from storage, normalised by `client.normaliseServer`) and an email or mobile field.
  2. On submit (a user gesture): `permissions.request({origins: [server + "/*"]})`. If refused: "Access to the server was not
     granted." Then `GET /api/v1/auth/methods`. If `phone` is false: "This server does not offer phone sign-in. Use an API token."
  3. `POST /auth/phone/start` with `client:"extension"`, `label` = `"<Browser> on <OS>"` built from `navigator.userAgentData`/UA,
     reduced to the allowed charset.
  4. The waiting state is the same as the web (number, countdown, resend, cancel, poll every 2 s). `request_id` and `poll_secret` live
     only in the tab's memory **and** in `storage.session` (in memory only, never on disk, cleared at browser exit), so a reloaded tab
     can resume.
  5. On `approved`, `complete` (with `replaces_token` when an old token exists), then save `{server, token, token_id}` in
     `storage.local` (as manual entry does today) and clear the session entry. It shows "Signed in. You can close this tab." and focuses
     the popup state on the next open.
- **401 handling**: `client.call` already marks `kind:"auth"`. The popup then clears the token, keeps the server, and shows "Your
  sign-in ended (the token was revoked). Sign in with your phone again." with the same button.
- **Sign out** (options page): `DELETE /api/v1/tokens/current`, then clear the token locally even if the call fails.
- **Manual token** stays in options, unchanged (the fallback for servers without phone sign-in, and for scripts).
- **Chrome vs Firefox**: both open the tab and do the work there, so the popup lifetime does not matter. `storage.session` exists in
  Chrome 102+ and Firefox 115+ (the manifest already needs 128). Firefox uses `optional_permissions` for origins (already in the
  manifest) and Chrome uses `optional_host_permissions`. The flow calls `permissions.request` from the tab's click handler in both.
  No new permissions are needed (`tabs.create` needs none).
- **Tests** (there are none today): `extension/test/*.test.js` run with `node --test` (no dependencies). `client.js` already exports
  `module.exports`. `signinflow.js` follows the same pattern with fakes for `fetch`, storage and timers. Cases: normaliseServer
  table; start → pending → approved → complete stores the token and clears the session state; denied, expired, superseded, 429 with
  Retry-After, network backoff; resume from `storage.session`; `replaces_token` sent when present; 401 in `call` clears the token;
  label sanitiser. `build.sh` copies only `src/`, so the tests are never shipped. Add `extension/test/run.sh` and a CI step.

---

## 7. Threat model

| Threat | How | Mitigation (MVP) | Later |
|---|---|---|---|
| Real-time phishing relay | A fake login page relays the identifier to the real server and shows the victim the real number. The victim approves and the attacker's browser completes. | The phone shows the requester IP, browser summary, client type and the **server host**. Wording: "Only approve if you are signing in right now, on that browser". The 120 s life and single use. Number matching stops blind approvals, not a relay; this is stated in the docs. | Passkeys/WebAuthn (origin-bound). Warn when the requester IP differs from the phone's current public IP. |
| MFA fatigue / prompt bombing | Repeated starts for a known email. | Number matching (no one-tap approve). 10 rings/hour per account, then phantoms. 3 denials → 1 h suspension + audit + email. "It wasn't me" counts. One active request per account. | User-visible history of recent sign-in requests. |
| Request flooding | Many starts with random identifiers. | Per-IP and per-identifier limits, a 500-pending server cap, a 24 h purge. Phantoms cost one row and no FCM. | Persistent limiter for multi-replica. |
| Enumeration | Compare answers or timing for existing and absent accounts or phones. | An identical `200` shape. The phantom row is written in both cases. Rings run on the executor. Status answers stay `pending` → `expired` for phantoms. `denied` carries no reason. Invalid syntax is the only `422`. | Statistical timing test in CI (§9). |
| Timing | The lookup cost differs (blind index vs email). | Both paths do one indexed lookup, one HMAC and one insert. The blind-index HMAC is always computed, even for emails. | — |
| poll_secret theft | Logs, Referer, history, extensions on the page. | Header only, never a URL. Stored hashed. Bound to the web cookie for `complete` (HttpOnly, SameSite=Strict). Short life. The phone must still approve. | — |
| Push forging / replay (M3) | Replay a captured FCM message, or forge one for a fake request. | AES-GCM under the per-device push key (forging needs the key). A `push_id` unique per ring with the IV check. The phone notifies only after a signed GET confirms a pending request for this device (an old replay finds it expired → silent). | — |
| Decision replay | Re-post a captured approval. | TLS. The device request signature has a timestamp (300 s skew window). The approval signature binds request id + device id + number. Each request decides once (CAS). | — |
| IDOR | A device of account B reads or decides account A's request. A browser polls another id. | The device GET/POST checks account **and** the target list → 404. The status needs the secret (wrong → 404). | — |
| Login CSRF | An attacker's approved request is completed in the victim's browser, signing the victim into the attacker's account. | `complete` needs JSON content-type + a custom header (a preflight, no CORS allowed) **and** the binding cookie set on the browser that started (SameSite=Strict). | — |
| Malicious label | A phishing sentence shown on the phone. | Label only for the extension, restricted charset, 40 chars, shown as "Browser extension (…)". | — |
| Shared or unattended gateway phone | Anyone holding the phone approves. | The approval key needs an unlock per use, and approval is impossible without a screen lock. The setting is opt-in per phone. | Approval key attestation (prove UV-bound to the server). |
| Stolen unlocked phone | The thief approves sign-ins. | The same as a stolen phone today (it can already read SMS). The owner removes the device (the key is gone with it). | — |
| Mobile squatting | A user saves another person's number. | Unique per server. Matching gives the squatter nothing (approval goes to the squatter's own phone). `409 mobile_in_use` is rate-limited. | Verify the number by a code sent by SMS through the user's own phone (Q1). |
| Extension token leakage | Extension storage on disk. | Scopes `send`+`read` only, a label, revocable, self-revoke on sign out, at most 10 per account. | Device-bound or short-lived tokens. |
| SSRF | — | None: no outbound URL comes from input. FCM goes to Google only. | — |
| Logging | PII in logs. | Log the request id (8 chars), account (8 chars) and outcome. Never the identifier, number, IP, UA or token. The audit records metadata only. | — |
| Admin takeover via phone | — | Admins never match (D2), and admin login is unchanged. | — |

---

## 8. Data model and migration `0016_phone_signin` (SQLite/PG/MySQL)

```
login_requests
  id               String(32)  PK        -- public request id (not a credential), 128-bit random
  account_id       String(32)  NULL FK accounts.id ON DELETE CASCADE   -- NULL = phantom
  client           String(10)  NOT NULL  -- web | extension
  label            String(40)  NULL
  poll_secret_hash String(64)  NOT NULL  -- SHA-256 hex
  binding_hash     String(64)  NULL      -- SHA-256 hex of the web cookie value
  number           SmallInt    NOT NULL  -- 10..99
  decoys           String(8)   NOT NULL  -- "23,81"
  device_ids       Text        NOT NULL  -- JSON list (<= 5) of targeted devices, [] for phantoms
  status           String(12)  NOT NULL  -- pending|approved|completed|denied|expired|cancelled|superseded
  reason           String(16)  NULL      -- declined|wrong_number|not_me
  requester_ip     String(45)  NOT NULL
  requester_ua     String(80)  NULL      -- family + OS summary only
  rings            SmallInt    NOT NULL default 0
  last_ring_ts     Integer     NULL
  created_ts, expires_ts, decided_ts, completed_ts  Integer
  decided_device_id String(32) NULL
  INDEX (account_id, status), INDEX (status, expires_ts)
accounts
  + mobile_enc   LargeBinary NULL        -- envelope-encrypted E.164, AAD = account id
  + mobile_bidx  String(64)  NULL UNIQUE -- HMAC-SHA256(K_mobile, e164) hex
  + phone_auth_suspended_until Integer NULL
devices
  + approval_pubkey Text NULL, approval_key_ts Integer NULL
settings
  auth_settings JSON gains "phone_signin_enabled" (no new table)
```

The ring and denial counters for D9 are counted from `login_requests` rows in the last hour (`rings`, `status='denied'`), so they
survive restarts and need no in-memory state. The new repo is `LoginRequestRepo` (named operations: `create`, `get`,
`transition(id, from, to, **fields)`, `pending_for_device`, `count_recent`, `purge_before`), behind the repository interface as §10
requires. `mobile_bidx` uses a server-wide key, so a database-only leak does not reveal numbers. A leak of both the database and
the key does, as for the other blind indexes, because the E.164 space is small. This is documented.

---

## 9. Test plan

**pytest (server)**, on SQLite plus the PG/MySQL CI matrix:
- *Start matrix*: identifier kind {email, mobile in local format, mobile E.164, invalid} × account {active user with a capable phone,
  user with no phone, phone without cap, phone without approval key, blocked device, admin, pending, invited, disabled, Google-linked,
  suspended, over the ring cap, nonexistent}. Assert the identical status code, key set and value types. Assert the ring
  happens only in the first case, and only on the executor (a fake FCM records the calling thread; none during the request).
- *Lifecycle*: approve → complete (session or token); wrong number → denied; deny/not_me; expiry (fake clock); approved but not
  completed within 60 s → `410`; double complete → `409`; cancel; supersede; resend cooldown and the 3-ring cap; two devices racing
  (one winner, `auth_resolved` rung to the other).
- *Binding*: complete without the cookie (web) → `403`; wrong secret → `404` everywhere; a `text/plain` body → `415`; the secret in a
  query string is ignored.
- *IDOR*: a device of another account, an untargeted device of the same account, a phantom id → `404`. A user session cannot read
  another request.
- *Limits*: per IP, per identifier, server-wide pending cap, per-account hourly ring cap → phantoms, 3 denials → suspension + audit
  (+ email when SMTP is configured).
- *TOTP account*: phone sign-in yields a full session with no challenge (D14).
- *Admin*: toggle off → `404 phone_signin_disabled`; enabling without FCM → `422`; counts are integers only; audit holds field
  names only.
- *Account mobile*: normalisation, re-auth required, `409 mobile_in_use`, encrypted at rest (the raw column has no digits),
  blind-index lookup, clear.
- *Tokens*: label/scopes, `replaces_token`, the 10-token cap, `DELETE /tokens/current`.
- *Doorbell*: `auth`/`auth_resolved` seal/open, a unique push_id per ring, the size fits.
- *Docs*: `test_api_docs.py` passes with the new headings. `test_icon_lint.py` passes with the §4.1 entries.
- *Timing smoke*: 200 starts each for existing and absent identifiers with a fake FCM; the median difference < 5 ms (a guard, not a
  proof).
- *Logs*: caplog shows no identifier, number, IP or token.

**node**: `phoneflow.test.js` (every state, timers faked, backoff, the countdown announcement only at 30 s); a tablist keyboard model
test; extension tests per §6.

**Chromium (headless, existing web e2e helper)**: the login page with phone enabled shows the Phone tab selected. Keyboard tab
switching. A stub phone (the test calls the device endpoints with a test key) approves, and the page lands on `/`. With phone
disabled, the page is identical to today (snapshot of the form markup). A 360 px viewport has no horizontal scroll.

**Android JVM**: §5.2. **Contract vectors** `docs/test-vectors-phone-auth.json`: sealed `auth` and `auth_resolved` doorbells (push key,
push_id, rid, expected `p`/`i`); the canonical approval string with a fixed P-256 public key and a signature that verifies; the
approval-key proof string; identifier normalisation cases (`0412 345 678` with `DEFAULT_REGION=AU` → `+61412345678`); sample
start, status, device-view and decision bodies. Server, Android and extension tests all read this file.

---

## 10. Task breakdown (S ≤ ½ day, M ≈ 1 day, L ≈ 2-3 days)

Three worktree implementers. **S0 lands first** (the contract). After that A and E work against it with fakes, and they integrate
against a running S branch at the end.

| # | Who | Task | Size | Depends |
|---|---|---|---|---|
| S0 | S | Contract: `docs/api.md` "Phone sign-in" section + doorbell types, `docs/test-vectors-phone-auth.json` and its generator script | M | — |
| S1 | S | Migration `0016_phone_signin`, `LoginRequestRepo` (3 backends), accounts/devices columns | M | S0 |
| S2 | S | `phoneauth.py` service: identifier normalisation, eligibility, phantom path, the state machine, caps, suspension, purge sweep, ring executor | L | S1 |
| S3 | S | Public endpoints (`methods`, `start`, `status`, `resend`, `cancel`, `complete`), cookie binding, limits, token issue + `DELETE /tokens/current` | M | S2 |
| S4 | S | Device endpoints (`approval-key`, `auth/pending`, `auth/{id}`, `decision`), `auth`/`auth_resolved` doorbells, the `phone_auth` cap in `KNOWN_CAPS` | M | S2 |
| S5 | S | Account mobile API + Account security card | M | S1 |
| S6 | S | Admin setting (`authconfig.py`, wizard step 6, counts, setup-status item, audit) | S | S2 |
| S7 | S | Login page tabs, `phoneflow.js`, waiting UI, icon-lint entries, node + Chromium tests | L | S3, S6 |
| S8 | S | Docs: `self-hosting.md` (enable it, what users must do), `android.md` cross-links, `acceptance-phase1.md` rows | S | S7 |
| A1 | A | `auth`/`auth_resolved` in `DoorbellProcessor`, `AuthFetchWorker` + API client methods (signed GETs/POST), vectors test | M | S0 |
| A2 | A | `ApprovalKeyStore`, registration, invalidation handling, the setting row, the heartbeat cap, wipe on unpair | M | S0 |
| A3 | A | Notification channel, builder (redacted public version, Deny action, timeout), cancel on resolved | S | A1 |
| A4 | A | `ApprovalActivity` + `ApprovalViewModel`, number choice, BiometricPrompt + CryptoObject signing, all outcome states, app-open pending check | L | A1, A2 |
| A5 | A | Checklist rationale + optional Screen lock row, `docs/android.md` section, log hygiene | S | A4 |
| E1 | E | Node test harness (`extension/test`, `node --test`, CI step) + tests for the existing `client.js` | S | — |
| E2 | E | `signinflow.js` + `signin.html/js` (permission request, methods, start, wait, complete, `storage.session` resume) | M | S0, E1 |
| E3 | E | Popup entry + 401 re-prompt, options Sign out (`DELETE /tokens/current`), manual token kept, README | S | E2 |
| X1 | controller | Integration on one branch: re-chain the migration, run all suites, then the S25 acceptance below | M | all |

---

## 11. Hardware acceptance (Samsung S25, Android 15, plus Chrome and Firefox on desktop)

1. Admin enables phone sign-in. The login page shows the Phone tab by default, and Password still works.
2. A user saves a mobile number on Account security, and turns on "Approve sign-ins" in the app (fingerprint prompt once).
3. Web sign-in with the mobile number in local format: the notification arrives in < 5 s (Wi-Fi, and mobile data with Wi-Fi off).
4. Pick the right number + fingerprint → the browser is signed in. A TOTP account is signed in with no code.
5. Pick a wrong number → the browser says refused. Three refusals → suspended for an hour, password still works, audit row present.
6. Phone in Doze (screen off 30+ min) and the app swiped from recents: the ring still arrives, or the app-open fallback shows it.
7. POST_NOTIFICATIONS denied: no notification; opening the app shows the pending request; the browser hint is correct.
8. Fingerprint cancelled → PIN fallback works. Enrol a new fingerprint → approval is turned off with a clear message, and turning it
   on again works.
9. Two phones on one account: approve on one, and the other's notification disappears.
10. The lock screen shows only "Sign-in request", with no host, IP or number.
11. An unknown email and a known email without a phone look identical in the browser (same waiting screen, same expiry text).
12. Extension (Chrome and Firefox): sign in with the phone from the sign-in tab, the token appears under API tokens with the label,
    send a text, revoke it in the web → the popup asks to sign in again. Sign out revokes it.
13. Logcat during all of the above shows no number, IP, email or token (`adb logcat -s GwAuth GwDoorbell`).

---

## 12. Later

SSE for the waiting page (needs a stream class with its own small cap and a cookie-bound id). GeoIP city on the phone. Passkeys.
Key attestation of the approval key. A "recent sign-in requests" list on Account security. Mobile number verification by SMS
through the user's own phone. Phone sign-in for Google-linked accounts. Persistent limiter for multi-replica.

## 13. Open questions (most important first, each with the recommended default)

1. **Mobile number verification.** Accept a typed number unverified (unique, first come), or verify it by a code sent by SMS from the
   user's own paired phone? *Recommended: unverified in the MVP.* A squatter gains nothing (approval still goes to their own phone),
   and verification can be added without schema change.
2. **Phone-side opt-in.** Must each phone turn on "Approve sign-ins" (default off), or should it switch on automatically when the
   server enables the feature? *Recommended: opt-in per phone.* Gateway phones often sit unattended on a desk.
3. **Screen lock required to approve.** Refuse approval on a phone without a screen lock? *Recommended: yes* (D13). Without it the
   approval is possession only and could not satisfy TOTP.
4. **Approval satisfies TOTP, with no setting.** *Recommended: yes* (D14). An admin switch "also ask for the TOTP code" can come later
   if wanted.
5. **Enumeration-safe wording versus an explicit "this account has no phone that can approve".** *Recommended: generic wording
   always* (D6, §2.2). On a small private server the explicit message would be friendlier. Say if you prefer that, as an admin
   setting.
6. **Accept the username as an identifier too?** You asked for email or mobile. Many self-hosted accounts have neither set.
   *Recommended: no for the MVP.* The phone tab says "email or mobile number", and the Password tab covers usernames. Adding it is a
   one-line lookup if you want it.
7. **Extension waits in a tab, not in the popup.** *Recommended: tab* (D17). It survives blur and the Firefox permission prompt.
8. **Lockout email.** Email the user when phone sign-in is suspended after denials (when SMTP is configured)? *Recommended: yes.*
9. **Google-linked accounts.** Keep them out of phone sign-in in the MVP? *Recommended: yes* (D3).
