# Phone-approved sign-in (web app and browser extensions) — Design

Status: revised after the user's rulings (second draft). Date: 2026-12-25. Branch: `feature/phase1`. Documentation only; no
product code is changed by this spec.
Adds to `2026-12-24-sms-gateway-design.md` §7 (accounts, extensions) and §8 (security), on the user's request:
*"can you add auth via the app.... allow webapp signing to enter email or mobile number. check against local users and push an auth
message to the app on the phone to verify access. add option in settings on the webapp (admin) to enable the app auth and refactor
login to show tab (default) for phone auth when enabled. task a sub agent to auth browser extensions in the same way."*

The model is **push approval with number matching**, as in Microsoft Authenticator. The browser (or extension) shows "Sign-in
pending" and a 2-digit number. The account's registered phone gets an encrypted FCM push, shows a notification, and its approval
screen offers three 2-digit numbers. The user taps the matching number and the request passes. Otherwise it times out after
2 minutes and must be restarted.

## 0. Changes from the first draft (user rulings, 2026-12-25)

1. **Identifiers.** The account email, **or a mobile number already registered against the account**: the optional account `mobile`
   field **and** the SIM numbers that the account's registered devices report (best-effort, since many carriers expose no number).
   An identifier that matches zero accounts, or more than one, is a no-match. Username is not an identifier.
2. **Who rings.** Only existing active user accounts with at least one active registered device that has phone sign-in on. Everyone
   else gets the same generic answer through the phantom request, which is kept.
3. **The push carries the challenge.** The encrypted `auth` doorbell carries the request time, account id, correct number, a
   single-use random `state`, request id, expiry and the expected mobile. The push alone is enough to render the approval screen.
   The phone picks two distinct decoys itself and shuffles the three numbers. The server no longer sends choices.
4. **Decision signed with the existing device key.** The decision is a normal signed device request (`METHOD|path|sha256(body)|ts`)
   with `{account_id, mobile, state, chosen_number, decided_ts, uv, decision}`. The second "approval key", its endpoint and its
   column are **removed**.
5. **Fingerprint is an app setting.** "Require fingerprint to approve sign-ins" is **on by default** and can be turned off. The app
   enforces it with `BiometricPrompt`, not with a Keystore-bound key. The decision reports `uv: true|false`. The rule "no approval
   without a screen lock" and the Android 11+ requirement are **removed**: the minimum is the app's `minSdk 26`.
6. **TOTP.** An approval counts as the second factor **only with `uv=true`**. With `uv=false` on a TOTP account, the browser asks
   for the authenticator code after the approval (§2.4).
7. **Notification.** High priority. Tapping it opens the approval screen, and a **Deny** action is available. There is no one-tap
   approve. The notification is cancelled when the request is resolved or expires.
8. **Login page.** Tab 1 **Phone** (default when enabled). Tab 2 **Password** holds **both** the username/password form **and** the
   Google button. The Google button moves into tab 2.
9. **Doorbell nonce.** Each ring has a fresh `push_id`, and the payload is deterministic for each `push_id`. This aligns with the
   Task 66 fix of nonce reuse for the existing doorbell types.
10. **Signed GET.** It is now optional (enrichment and freshness), not a gate before showing the screen. The decision POST is the
    authoritative check (§5.2).
11. **Open questions.** All earlier ones are answered by the rulings. §13 lists two new, non-blocking ones with defaults.

Fixed context (from the existing design and code; not reopened here):
- Roles are disjoint (`docs/api.md`). Administrators own no phones and cannot use user features, and admin sign-in stays
  password + TOTP.
- The doorbell is a constant-size AES-256-GCM FCM data message: a 512-byte padded plaintext, `IV = HMAC(push_key, push_id)[:12]`
  (`crypto/doorbell.py`). FCM and Google see only ciphertext.
- Device requests are signed with the device's registered ECDSA P-256 key (`deviceauth.py`, 300 s skew).
- Local username/password sign-in can never be turned off (`authconfig.py`). Phone sign-in is an addition.
- Rate limits and live state are in-process behind interfaces, and the server is tested on a single replica (§14a).
- The Content-Security-Policy is not touched. The new login code is same-origin static JS like `login.js`, with no inline script
  and no new origins.

---

## 1. Decisions in one table

| # | Question | Decision |
|---|---|---|
| D1 | Identifier | One text field, "Email or mobile number". If it contains `@` it is an email (`normalise_email`, match `accounts.email_norm`). Otherwise it is parsed with `phonenumbers` + `DEFAULT_REGION` into E.164 and matched against (a) `accounts.mobile` and (b) the `sims.number` of the account's **non-removed devices** (any status except revoked, so a phone that is briefly offline still identifies its account). |
| D2 | Match rule | The identifier must resolve to **exactly one account**. Zero matches, or more than one account (the same SIM on two accounts, or A's mobile field equal to B's SIM), is a **no-match**. Since D25 (Task 74b) two accounts can no longer hold one number, so "several" only remains for data written before it; the rule stays as the safety net. A no-match takes the phantom path (D6). |
| D3 | Who can be rung | The account is `role=user` and `status=active`, phone sign-in is not suspended for it, and it is under the hourly ring cap. It has ≥ 1 *ringable* device: `status=active`, not blocked, FCM token + push key present, and heartbeat cap `phone_auth` (the app's "Approve sign-ins on this phone" is on). At most 5 devices are rung. Anything else is a phantom. |
| D4 | Google/Firebase mode | **Revised (task 70, user ruling):** "the auth is for existing accounts only with already registered devices: the email address or the mobile attached to an existing account." Phone sign-in works for any existing active `user` account with a ringable phone, **including Google-linked accounts** (`external_id` set, no local password): they have an email, so identifier resolution works. Approval on the phone is the whole sign-in for them (they have no local TOTP; `uv=false` does not ask for a code). `complete` creates the same cookie session as a Google sign-in. Admins stay excluded, as do accounts not `active` (invited-but-unclaimed, pending, disabled). Setting the account mobile number still needs a password re-auth, so a Google-only account identifies by email or by a SIM number its phone reports. |
| D5 | Storage of numbers | `accounts.mobile` is new, optional, E.164, envelope-encrypted (`mobile_enc`) and set on Account security. SIM numbers are already encrypted (`sims.number_enc`). Both get a **server-wide HMAC lookup index** (`login_bidx`, key `HKDF(master_key, "smsgw|login-bidx")`). It is server-wide because sign-in must find the account before it knows it. `accounts.mobile` is unique per server. SIM indexes are not unique per row (several phones of ONE account may report one SIM), but D25 makes a number unique per **account** across both indexes. |
| D6 | Enumeration | `start` always answers `200` with the same shape and the same database work. A no-match or a non-ringable account stores a **phantom** request (`account_id` NULL), which can only end as `expired`. The FCM ring runs on a background executor, never inside the request. Invalid syntax (`422`) depends only on the string. |
| D7 | Number matching | The server picks the correct number (10-99) and sends it in the push. The browser shows it as "Sign-in pending: **47**". The phone adds two **distinct random decoys** (10-99, ≠ the correct number), shuffles the three and shows them. A wrong pick is a **refusal**. |
| D8 | Lifetime | **120 s**, single use, **one active request per identifier** (a new start with the same identifier supersedes the old one, `superseded`, phantom or real, keyed by the identifier's `login_bidx` in `login_requests.ident_bidx`, migration 0018; Task 74a, review H1: superseding by account was an existence and identifier-linkage oracle). Only one request **per account rings**: a real start retires the account's other pending requests on the phones only (targets marked used, `auth_resolved`), and to the browser they stay `pending` and expire exactly like a phantom. The browser can cancel and the phone can deny. After approval, `complete` follows within 60 s (5 min while waiting for a TOTP code, §2.4). After expiry the user restarts. |
| D9 | Fatigue caps | At most **10 rings per rolling hour per account** (starts + resends); after that, starts become phantoms. **3 refusals** within an hour (deny, wrong number, "It wasn't me") suspend phone sign-in for that account for **1 h**, write an audit entry and send an email when SMTP is configured. Password sign-in is unaffected. |
| D10 | Rate limits | `start`: 10/min and 60/h per client IP, plus 5 per 15 min per identifier (keyed by `login_bidx` or the email HMAC, never the raw value). Status poll: 60/min per request and 240/min per IP. Resend: a 30 s cooldown and at most 3 rings per request. Server-wide: at most 500 pending requests, then `429` for everyone. |
| D11 | Browser binding | `start` returns a 256-bit `poll_secret`, held only in memory and sent in the `X-Login-Secret` header, never in a URL. For `client=web` it also sets the `__Host-smsgw_plogin` cookie (HttpOnly, `SameSite=Strict`, 180 s). It only binds the browser to the request: every verified step's answer re-issues it (a `status` poll with the matching cookie; the `totp_required` answer of `complete`, past the 300 s code window), so the request state alone decides how long a step is redeemable and a TOTP code is judged when it arrives (Task 74a, review M2 and user ruling). `complete` needs both. Only SHA-256 hashes are stored. |
| D12 | Push content | The `auth` doorbell plaintext (encrypted per device) carries `rid` (request id), `ts` (request time), `aid` (account id), `n` (the correct number), `st` (state: 128-bit random, base64url, **single use**, unique per request *and* device), `exp` (expiry), `m` (the expected mobile, §2.3), plus the usual `v`, `type`, `server_url`, `push_id`. It also carries `challenge_key`, but **derived** (D13). It fits the 512-byte pad (~330 bytes). `auth_resolved` carries `rid` only. |
| D13 | Doorbell nonce | `push_id` = fresh `secrets.token_urlsafe(16)` **per ring** (each resend is a new push_id, with the same `st`). The payload for a push_id is fully determined at ring time and never re-sealed with different bytes. `challenge_key` = base64(`HMAC-SHA256(push_key, "smsgw/doorbell/challenge_key/v1\0" + push_id)[:16]`) (as Task 66 landed it in `smsgw/doorbell.py`) instead of fresh randomness, so a retry of the same push_id is byte-identical. This follows the **Task 66** fix (no AES-GCM nonce reuse in the existing types). Whatever Task 66 lands as the shared helper is used here, not a second copy. |
| D14 | Decision | `POST /api/v1/device/auth/{rid}/decision`, signed with the **existing device key** (the standard device signature). Body `{account_id, mobile, state, chosen_number, decided_ts, uv, decision, reason?}`. The server checks the signature, that the device belongs to `account_id` and is a target, that the state matches, is unused and unexpired, that `mobile` matches, and that `chosen_number == n`. Then it CASes `pending → approved`. There is no second key. |
| D15 | User verification | App setting **"Require fingerprint to approve sign-ins"**, default **on**. When on, `BiometricPrompt` (fingerprint/face, or the screen lock) must succeed before the decision is sent, and `uv=true`. When off, or for Deny, nothing is asked and `uv=false`. The app enforces it, not Keystore: the server trusts the honest app's `uv` bit, as it trusts the app for everything else on a paired phone. |
| D16 | 2FA | Account with TOTP + `uv=true`: the approval is the second factor and the user is signed in. Account with TOTP + `uv=false`: after approval, the browser must also enter the TOTP or recovery code (§2.4). Account without TOTP: approval signs in, with either `uv` value. |
| D17 | Live updates | **Polling only** (2 s). An anonymous SSE stream would let anyone hold waitress threads and the 16-stream cap. |
| D18 | Extension | A **sign-in tab** (`src/signin.html`) runs the flow, because MV3 popups close on blur and on the Firefox permission prompt. `complete` with `client=extension` returns an API token (`send`+`read`, label `Browser extension (<label>)`), shown once and revocable. The new `DELETE /api/v1/tokens/current` signs out. Manual token entry stays in options. |
| D19 | Admin setting | `phone_signin_enabled` in `auth_settings` (env default `PHONE_SIGNIN_ENABLED=false`). It is on Settings, Authentication, step 6. It needs FCM configured (`422 push_not_configured`). The page shows counts only. |
| D20 | Login page | Tabs: **Phone** (default when enabled) and **Password** (username/password **and** Google). When disabled, the page is as today, with no tabs and Google below the form. |
| D21 | Phone opt-in | App setting **"Approve sign-ins on this phone"**. It is **on by default** after the user's rule "existing accounts with already registered devices" (Q1). The app advertises `phone_auth` in the heartbeat `caps` while it is on. Turning it off removes the cap at the next heartbeat (sent at once). |
| D22 | Several phones | All targets ring with their own `st`. **The first decision wins** (CAS). The others get `auth_resolved` and cancel. A late one gets `409 already_decided`. |
| D23 | Out of scope | "Remember this browser", GeoIP, passkeys, phone sign-in for admin accounts, and password reset by phone. |
| D24 | Migration | **`0016_phone_signin`** (re-chained on merge, as MMS D19). |
| D25 | One account per number (Task 74b, the operator's design for final-review-phoneauth.md H2/M1) | A phone number (a SIM number a phone reports, normalised to E.164, or the account mobile field) and a phone (`hardware_id`) are registered on **one account at a time** among non-revoked devices and existing account mobiles: **first registration wins**. Pairing (new device or re-pair) and `PUT /account/mobile` are refused `409 number_registered_elsewhere` with "This phone number is already registered on another account. Contact the server administrator." (nothing written; a pairing code stays unspent); a heartbeat SIM list stores such a SIM without its number (`sims_withheld`). The same hardware on the same account stays an in-place re-pair. The check runs in the writing transaction under a lock row (race-safe on SQLite, PostgreSQL, MariaDB). Every refusal is an admin audit entry `device.number_conflict` (actor = attempting account, target = holding device or account, ids only) plus a WARNING log line; the holder's devices get an `alerts` entry (Devices page) and a `notice` doorbell `{kind: number_conflict, ts}` (at most one per holder per attempter per 24 h). Removing (or revoking) the device frees the number. SIM numbers keep identifying accounts (no admin toggle). Limits, stated to operators: carriers often hide the number; nothing verifies the number a phone reports; the uniqueness rule is the control; conflicts go to the admin audit log. Migration `0019_number_uniqueness` (`devices.number_alert_ts`, `number_notices`). Supersedes the "verified mobile" proposal of the review. |

---

## 2. Flow

```
browser / extension tab                          server                                   phone(s) with cap phone_auth
 1 POST /auth/phone/start {identifier,client} ─► normalise, resolve exactly 1 account,
                                                 insert row (+ per-device state hashes)
   ◄─ {request_id, number_to_match, expires_in, poll_secret} (+ binding cookie for web)
 2 "Sign-in pending  47", countdown, polls       executor: ring `auth` {rid,ts,aid,n,st,exp,m} ─► FCM (ciphertext only)
                                                                                           3 decrypt, local checks, notify
                                                 ◄─ (optional) GET /device/auth/{rid} ────── 4 enrich: IP, browser, still pending?
                                                                                           5 tap -> screen: 23 · 47 · 81
                                                                                             [fingerprint if setting on]
                                                 ◄─ POST /device/auth/{rid}/decision ─────── {account_id,mobile,state,47,ts,uv,approve}
                                                 6 verify, CAS pending->approved, ring `auth_resolved` to others
 7 status -> approved
 8 POST .../complete ──────────────────────────► CAS approved->completed (or -> awaiting_code, §2.4)
   ◄─ session + csrf (web) | API token (extension) | {totp_required}
```

### 2.1 Identifier resolution (`phoneauth.py`, new)

1. Trim the value and limit it to 254 characters. If it contains `@`: `normalise_email`, then look up `email_norm`. Otherwise: parse
   with `DEFAULT_REGION`. An invalid number is `422 invalid_identifier`. Compute `login_bidx(e164)` and collect the account ids from
   `accounts.mobile_bidx` **and** `sims.login_bidx` (joined to non-revoked devices).
2. Distinct account ids: exactly 1 means a candidate; 0 or ≥ 2 means a no-match. Both paths always compute the HMAC and run both
   indexed lookups, so the cost is the same.
3. Candidate checks (D3). Any failure → phantom.
4. Rate-limit buckets are checked before the lookup.

SIM numbers come from register/heartbeat `sims[].number`. They are normalised to E.164 on write (already done for sending), and
`login_bidx` is written next to `number_enc`. A SIM without a number (the common carrier case) simply cannot identify the account;
email or the account mobile field still can. The Account security page says so.

### 2.2 What the person sees when nothing arrives

The waiting panel always shows, from the first second: "No notification? Open the SMS Gateway app on your phone. Sign-in approval
must be on in the app. Or use the Password tab." On expiry: "The request expired. Start again." The page never says "no account"
or "no phone".

### 2.3 The `mobile` value in the push and the decision

- Identifier was a mobile number: `m` = that number (E.164), the same for every target device.
- Identifier was an email: `m` = the target device's registered default-SIM number if one is registered, else `null`.
- The phone echoes `m` unchanged as `mobile`. The server compares it with the value stored for that (request, device) target. It is
  a binding value, not a secret. It lets the phone show "Sign-in with +61 4•• ••• 678" when the sign-in used a number.

### 2.4 TOTP after a `uv=false` approval

1. The phone approves with `uv=false` and the request becomes `approved` with `uv=0`.
2. The browser calls `complete`. The account has TOTP and `uv=0`, so the server moves `approved → awaiting_code` (a 5-min window) and
   answers `200 {"totp_required": true, "email_recovery": <SMTP configured>}`. No session is created yet.
3. The web shows the existing TOTP step (the same form and recovery-code checkbox as the password flow, from `login.html`). The
   extension tab shows the same two fields.
4. The browser calls `complete` again with `{"code"}` or `{"recovery_code"}`. The check goes through `TwoFactorService.check` with the
   **shared lockout** (`twofactor.reserve`). On success `awaiting_code → completed` and the result is a session or token, as usual.
   A wrong code answers `401 {"error":"invalid credentials"}` and stays in `awaiting_code` until the window or the lockout ends.
5. "Lost your authenticator?" is offered as in the password flow. It uses a TOTP challenge issued for this account at step 2
   (`twofactor.issue_challenge`), so `login/totp/email-recovery` works unchanged.

### 2.5 States

`pending → approved → completed`, `approved → awaiting_code → completed`, `pending → denied` (`declined | wrong_number | not_me`),
`pending → expired`, `pending → cancelled`, `pending → superseded`, `approved|awaiting_code → expired` (window passed). Every
transition is a conditional `UPDATE ... WHERE status=<from>`. Rows are purged 24 h after creation by the scheduler sweep.

---

## 3. API (new `docs/api.md` section "Phone sign-in", headings as `### \`METHOD /path\`` for `test_api_docs.py`)

All bodies are JSON. Errors are `{"error": ...}`. Every endpoint is `Cache-Control: no-store`.

### 3.1 Public (browser and extension)

**`GET /api/v1/auth/methods`** — **public.** `200 {"password": true, "google": <bool>, "phone": <bool>}` (server settings only).

**`POST /api/v1/auth/phone/start`** — **public**, no CSRF. Body `{"identifier", "client": "web"|"extension", "label"?}`. `label` is
for the extension only: 1-40 characters from `[A-Za-z0-9 ._()-]`. With `client=web` it is `422 bad_label`, so web pages cannot put
text on the phone.
- `200 {"request_id": "<22 base64url>", "number_to_match": 47, "expires_in": 120, "poll_secret": "<43 base64url>",
  "poll_interval_ms": 2000}`, the same for phantoms (which also get a random number). For web, the binding cookie is set
  (`smsgw_plogin` over plain-http `PUBLIC_URL`).
- `404 phone_signin_disabled`, `409 setup_required`, `422 invalid_identifier | bad_client | bad_label`, `429 rate_limited`.

**`GET /api/v1/auth/phone/{request_id}/status`** — header `X-Login-Secret`. `200 {"status": "pending"|"approved"|"awaiting_code"|
"denied"|"expired"|"cancelled"|"superseded"|"completed", "expires_in", "resend_in"}`. `denied` gives no reason. A wrong secret or an
unknown id → `404 not_found`.

**`POST /api/v1/auth/phone/{request_id}/resend`** — header as above. A new ring (a new `push_id`, the same `st`) to the targets.
`200 {"resend_in": 30}`, `429` during the cooldown or after 3 rings, `409 not_pending`. Phantoms answer the same.

**`POST /api/v1/auth/phone/{request_id}/cancel`** — header (+ cookie for web). `200 {"ok": true}`. Rings `auth_resolved`. Idempotent.

**`POST /api/v1/auth/phone/{request_id}/complete`** — header `X-Login-Secret`, `Content-Type: application/json` required (`415`
otherwise), and the binding cookie for web (`403 binding_mismatch` without it). Optional body `{"code"}` | `{"recovery_code"}`
(§2.4), and for the extension `{"replaces_token"}`.
- web: `200 {"account", "csrf_token"}` + the session cookie (`start_session`; `session["amr"]="phone"`).
- extension: `200 {"token": "smsgw_...", "token_id", "scopes": ["read","send"], "label"}`, shown once. A valid `replaces_token`
  of the same account is revoked in the same transaction. At most 10 live extension tokens per account (the oldest is revoked,
  audited).
- `200 {"totp_required": true, "email_recovery"}` (§2.4). `401 invalid credentials` (a wrong code). `409 not_approved`. `410 expired`.
  `404`. 10/min per IP.

**`DELETE /api/v1/tokens/current`** — **token** auth. Revokes the bearer itself. `200 {"ok": true}`.

### 3.2 Device (standard signed device requests)

**`GET /api/v1/device/auth/pending`** — pending requests that target this device: `200 {"requests": [<view>]}`. It is called when
the app opens or resumes, which covers a missed notification. The view carries the same fields as the push, so the screen renders
the same way.

**`GET /api/v1/device/auth/{request_id}`** — `200 <view>`, or `404` unless the request belongs to this device's account and targets
this device (phantoms are never visible). The view is `{"request_id", "status", "client", "label", "requester": {"ip", "ua"}, "ts",
"exp", "account_id", "n", "st", "m", "server"}`. `st` is returned only to that target device and only while pending. `ua` is the
family + OS summary from `live.py`. There is no location.

**`POST /api/v1/device/auth/{request_id}/decision`** — body:
`{"decision": "approve"|"deny", "account_id", "mobile": "+61412345678"|null, "state", "chosen_number": 47|null, "decided_ts",
"uv": true|false, "reason"?: "declined"|"not_me"}`. The signature is the normal `METHOD|PATH|SHA256_HEX(body)|TIMESTAMP` with the
device key, which signs the body. Server checks, in order (any failure → no state change):
1. The device signature (standard `require_device`).
2. `account_id == device.account_id`, and the device is a target of `request_id` → else `404`.
3. `SHA-256(state)` equals the target's `state_hash`, the target's state is unused, and the request is `pending` and unexpired →
   else `409 already_decided | expired`, or `422 bad_state`.
4. `mobile` equals the target's stored `m` → else `422 bad_mobile`.
5. `decided_ts` is within 300 s of the server time → else `422 bad_ts`.
6. For approve: `chosen_number == n` → CAS `pending → approved`, store `uv` and `decided_device_id`. Wrong number → CAS
   `pending → denied (wrong_number)`. Deny → `denied (declined|not_me)`. Every outcome marks this target's state used.
Answers: `200 {"status": "approved"|"denied"}`, `409`, `404`, `422 bad_decision | bad_state | bad_mobile | bad_ts`. 30/min per device.

### 3.3 Account (session)

**`GET /api/v1/account/mobile`** — `200 {"mobile"|null, "phone_signin": {"enabled", "sim_numbers_known": <count>,
"approving_devices": [{"id","name"}]}}`.
**`PUT /api/v1/account/mobile`** — `{"mobile", "password", "code"?|"recovery_code"?}` (re-auth and lockout as for the email change).
`200`, `409 number_registered_elsewhere` (D25: another account holds it as its mobile field or as a SIM of one of its phones; was `mobile_in_use`) (5/hour per account), `422 invalid`. **`DELETE`** clears it. Audited `account.mobile.set|clear` with no
number.

### 3.4 Admin (session, admin)

`GET/PUT /api/v1/admin/auth` gain `phone_signin_enabled`. The GET adds `phone_signin_ready` (FCM configured) and
`phone_signin_counts: {"users_with_email", "users_with_mobile_field", "users_with_sim_number", "users_with_approving_phone"}`
(counts only). PUT without FCM → `422 push_not_configured`. Field names are audited. `setup-status` gets an optional item
`phone_signin`.

### 3.5 Doorbell

The types become `send|sync|ping|contacts|contacts_apply|unpair|auth|auth_resolved` (`DOORBELL_TYPES`, `RingType`, `docs/api.md`).
`auth` plaintext JSON (sorted keys, compact): `{"aid","challenge_key","exp","m","n","push_id","rid","server_url","st","ts","type":
"auth","v":1}`. `auth_resolved`: `{"challenge_key","push_id","rid","server_url","type":"auth_resolved","v":1}`. `push_id` is fresh
per ring and the payload is deterministic per `push_id` (D13). Old apps ignore unknown types. Vectors:
`docs/test-vectors-phone-auth.json`.

---

## 4. Web design

### 4.1 Login page (`login.html`, `login.js`, new DOM-free `phoneflow.js`)

- **Disabled**: exactly as today (the form, then "or sign in with Google").
- **Enabled** (`data-phone="1"`): `<div role="tablist" aria-label="Sign-in method" hidden>` with two `role="tab"` buttons from
  `SG.tabButton` (`proxytabs.js`): **Phone** (default, `aria-selected="true"`) and **Password**. Each controls a `role="tabpanel"`.
  - **Phone panel**: "Email or mobile number" (`autocomplete="username"`), primary **Send to my phone**, and the muted line
    "Administrators sign in on the Password tab."
  - **Password panel**: the existing username/password form, the TOTP second step, lost-authenticator and recovery notice, **and
    the Google button** below them ("or sign in with Google"). The Google SDK still initialises on page load, so the popup opens
    inside the click.
  - Keyboard: arrow Left/Right/Home/End with a roving `tabindex`, Enter/Space activates, and focus goes to the panel's first field.
    The icon lint's `NON_ICON_ROLES` already exempts role=tab.
  - **No JS / broken JS**: the tablist and the phone panel start `hidden`, so the password panel (with Google) shows as today. JS
    unhides the tablist and selects Phone.
- **Waiting state** (replaces the phone form, focus on its heading "Sign-in pending"):
  - "On your phone, open the notification and tap this number:", then the number shown very large
    (`<p class="match-number" aria-label="Number to match: 47">47</p>`).
  - A countdown "Expires in 1:47", not in a live region. A `role="status"` announces only "30 seconds left" and the outcome.
  - **Resend to my phone** (cooldown "Resend in 23 s"), **Cancel** (icon `x`), the §2.2 hint, and **Use password instead** (cancels
    and switches tabs).
- **Outcomes**:
  - `approved` → `complete`, then the same redirect as `login.js`.
  - `totp_required` → the TOTP step is shown inside the phone panel (the same markup and logic as `loginflow.js`, posting to
    `complete`).
  - `denied` → "The sign-in was refused on your phone."
  - `expired` → "The request expired. Start again." with **Start again**.
  - `superseded` → "A newer sign-in request replaced this one."
  - `429` → "Too many attempts. Try again in N minutes, or use the Password tab."
  - Network errors: polling backs off (2, 4, 8, 10 s) until expiry.
- **Mobile layout**: the tabs are a full-width segmented control ≥ 44 px high. The number is `clamp(3rem, 18vw, 5rem)`. No horizontal
  scroll at 360 px.
- **Icon-lint allow-list entries** (`test_icon_lint.py`):
  - Group 2: `phone-submit` (primary submit of the phone form), `phone-resend` (the one action of the waiting panel), `phone-retry`
    (restart after expiry/refusal), `phone-totp-verify` (the TOTP step after a phone approval).
  - Group 3: `mobile-save` (changes a sign-in identifier).
  - Group 5: `phone-signin-save` (Authentication wizard step 6).
  - `phone-cancel` and `phone-use-password` stay icon-only.

### 4.2 Account security (`security.html`)

New card **"Phone sign-in"**: the mobile number field (Save/Remove with password + code), "Numbers your phones report: 1" (count
only, plus the note that many carriers do not report a number), and "Phones that approve sign-ins" (device names, or "Turn on
*Approve sign-ins on this phone* in the app"). It explains that the browser shows a number and the phone offers three.

### 4.3 Admin: Settings, Authentication, step 6 "Phone sign-in" (optional)

A toggle with Save. Preconditions: Push messaging configured (required; the toggle is disabled until it is), SMTP (optional, for
lockout emails). The four counts from §3.4. Text: users only, administrators keep password + two-factor, password and Google stay
on the Password tab. The Overview gets an optional **Phone sign-in** card.

---

## 5. Android design

### 5.1 Pieces

| Piece | Where | Notes |
|---|---|---|
| Doorbell types | `DoorbellProcessor` + `DoorbellActions.requestAuth(AuthRing)` / `resolveAuth(rid)` | Parses `rid`, `ts`, `aid`, `n`, `st`, `exp`, `m`. Each must have a strict format (`rid`/`st` base64url 22-43, `n` 10-99, `exp` > now and ≤ now + 300 s, `aid` = the paired account id from `GET /device/account`, cached), else drop `doorbell_bad_auth`. Dedupe on `push_id` (as today) and on `st` (a `st` already decided locally is dropped). |
| Local store | `AuthRequestStore` (encrypted KV, as `GatewayState`) | Holds pending rings by `rid` until `exp` + 60 s: the data needed to render and to build the decision. It is wiped with the pairing (`PairingDataWiper`) and purged when the time passes. |
| Notification | Channel `signin_requests` "Sign-in requests", `IMPORTANCE_HIGH` (heads-up), `CATEGORY_STATUS` | Title "Sign-in request". Text "Tap to review a sign-in to sms.example.com". Lock-screen public version "Sign-in request" (`VISIBILITY_PRIVATE`), with no number, IP or account. The tag is `rid`. `setTimeoutAfter(exp - now)`. The content intent opens `ApprovalActivity`. One action, **Deny** (a broadcast receiver posts deny with `uv=false`). There is **no Approve action**. It is cancelled on `auth_resolved`, after a decision, on expiry, and when a GET says the request is no longer pending. |
| No full-screen intent | — | `USE_FULL_SCREEN_INTENT` is limited to calling/alarm apps on Android 14+, and background activity starts are blocked. Heads-up + app-open fallback. |
| `ApprovalActivity` | Compose + pure `ApprovalViewModel` | It renders **from the push alone**: server host, the masked account, the masked `m` when present, the time, a countdown, and "Which number does your browser show?" with **three large number buttons**: `n` plus two distinct random decoys (10-99, ≠ n, from `SecureRandom`, shuffled once per `rid` and kept across rotation). Under them: **Deny** and **It wasn't me** (icon + text). The optional enrichment from the GET adds "Web browser · Chrome on Linux · 203.0.113.7". |
| Fingerprint | Setting "Require fingerprint to approve sign-ins", default **on** | When on, a tap on a number opens `androidx.biometric.BiometricPrompt` with `BIOMETRIC_STRONG or DEVICE_CREDENTIAL` on API 30+, and `BIOMETRIC_WEAK or DEVICE_CREDENTIAL` on API 26-29 (the combinations androidx supports there). Success → `uv=true`. Cancel → nothing is sent. If no biometric and no screen lock exist (`BIOMETRIC_ERROR_NONE_ENROLLED` / not secure), the screen says "This phone has no screen lock. Set one, or turn off *Require fingerprint* in Settings" and does not approve. When the setting is off, the tap sends at once with `uv=false`. Deny never asks. |
| Settings rows | Settings page | "Approve sign-ins on this phone" (default on; it drives the heartbeat cap `phone_auth`) and "Require fingerprint to approve sign-ins" (default on; turning it **off** asks for the fingerprint/screen lock once, if one exists, so a passer-by cannot silently lower it). |
| Setup checklist | `Checklist.kt` | Notifications (13+) is already a row; its rationale adds "and to show sign-in requests". There is no new required row. Without the permission, requests appear when the app is opened (`GET /device/auth/pending`), and the web hint covers that. |
| Decision | `AuthDecisionSender` (existing signed client, `DeviceAuthHeaders`) | Builds the §3.2 body from the stored ring, `decided_ts` = now, signs with the existing device key, and posts. A network failure is retried while the activity is open and before `exp`, never later. `409` shows "Already answered" or "This request expired". `404` shows "This request is no longer valid". |
| Multiple phones | — | Each phone has its own `st`. The first decision wins, and the others are cancelled by `auth_resolved` or the `409`. |
| Device removed | unchanged | An unpair wipes `AuthRequestStore` with everything else. |
| Logs | `GwAuth` | Only `rid` first 6 chars, the outcome and the error class. Never `n`, `st`, `m`, IP, account or host. `LogHygieneTest` gets the tag. |

The true minimum is the app's existing **`minSdk 26`**. No Keystore user-auth key and no Android 11+ requirement remain.

### 5.2 Signed GET: optional, and why

The push alone renders the screen (the user's rule), so a phone that has the push and network can approve without the GET. The app
still **does the GET once, in the background, when the screen opens** (and on `GET /pending` at app open), for two reasons. It adds
the requester IP and browser, which the push does not carry (to keep it small and free of requester data). It also spots an
already-resolved or expired request early, so the notification is cancelled. A GET failure never blocks the screen. The **decision
POST is the authoritative check** (signature, state, expiry, number, mobile), so skipping the GET cannot weaken anything. This covers
the M3 concern: a replayed or stale ring fails the local `exp`/`push_id`/`st` checks or the server's state check, and a forged ring
needs the per-device push key.

### 5.3 JVM tests

- `DoorbellProcessorTest`: `auth`/`auth_resolved` accepted; each malformed field is dropped; a foreign `aid` is dropped; an expired
  `exp` is dropped; a replayed `push_id` or decided `st` is dropped; old-type behaviour is unchanged.
- The vectors: open the sealed `auth` doorbell from `docs/test-vectors-phone-auth.json`; build the decision body and the signed
  string byte-for-byte equal to the vector.
- `ApprovalViewModel`: decoys are distinct, never equal `n`, are in 10-99 and stay stable across recreation (seeded fake random). It
  also covers every state: choose, prompting, sending, approved, wrong number, denied, already decided, expired, offline retry, no
  screen lock with the setting on, setting off → `uv=false` with no prompt.
- Notification builder: the public version has no PII, the tag is `rid`, the timeout is set, Deny only.
- Settings: the cap is advertised only when "Approve sign-ins" is on; turning fingerprint off needs a prompt when the phone is secure.
- `PairingDataWiper` clears `AuthRequestStore`.

### 5.4 Needs the S25

The `auth` FCM in Doze, with the app swiped away, and under Samsung "Deep sleeping apps". The heads-up and the redacted lock screen.
BiometricPrompt with fingerprint and with the PIN fallback. Behaviour with notifications denied. Start-to-notification time
(< 5 s target, Wi-Fi and mobile data).

---

## 6. Browser extension design (implementer E)

- **Popup**: with no token, one primary action **Sign in with your phone** opens `src/signin.html` in a tab, with a link "Use an API
  token instead" (options). Once signed in, the popup is unchanged.
- **Sign-in tab** (`signin.html`, `signin.js`, DOM-free `signinflow.js`):
  1. Server host (normalised by `client.normaliseServer`) and "Email or mobile number".
  2. On submit (a user gesture): `permissions.request({origins: [server + "/*"]})`, then `GET /api/v1/auth/methods`. If `phone` is
     false: "This server does not offer phone sign-in. Use an API token."
  3. `start` with `client:"extension"` and `label` = "<Browser> on <OS>", sanitised to the allowed charset.
  4. The waiting state as on the web: "Sign-in pending", the number, countdown, resend, cancel, poll every 2 s. `request_id` +
     `poll_secret` are in tab memory and `storage.session` (memory-only; a reloaded tab resumes).
  5. `approved` → `complete` (with `replaces_token` if one exists). `totp_required` → the code fields in the tab, then `complete`
     with the code (§2.4). It stores `{server, token, token_id}` in `storage.local` and clears the session entry, then shows "Signed
     in. You can close this tab."
- **401**: `client.call` already returns `kind:"auth"`. The popup clears the token, keeps the server, and offers phone sign-in again.
- **Sign out** (options): `DELETE /api/v1/tokens/current`, then clear the token locally whatever the answer.
- **Manual token** stays in options.
- **Chrome vs Firefox**: both run the flow in the tab, so popup lifetime is irrelevant. `storage.session` is in Chrome 102+ and
  Firefox 115+ (the manifest needs 128). Origins use `optional_host_permissions` in Chrome and `optional_permissions` in Firefox,
  both already declared. No new permissions.
- **Tests** (none today): `extension/test/*.test.js` with `node --test` and no dependencies. `client.js` already exports
  `module.exports`, and `signinflow.js` does too. Cases: the normaliseServer table; start → approved → complete stores the token; the
  TOTP branch; denied, expired, superseded, 429 + Retry-After, network backoff; resume from `storage.session`; `replaces_token`; 401
  clears the token; the label sanitiser. `build.sh` ships only `src/`. Add `extension/test/run.sh` and a CI step.

---

## 7. Threat model

| Threat | How | Mitigation (MVP) | Later |
|---|---|---|---|
| MFA fatigue / prompt bombing | Repeated starts for a known email or number | **Number matching** (no one-tap approve, and the attacker's number is unknown to the victim). One active request per account. 10 rings/h, then phantoms. 3 refusals → 1 h suspension + audit + email. | Recent-requests list on Account security. |
| Unlocked phone in an attacker's hand | Someone holding the unlocked phone, or a locked phone when the fingerprint setting is off, approves their own browser's request | Fingerprint on by default. Turning it off needs one unlock. With `uv=false`, TOTP accounts still need the code. **This is the residual risk when the user turns fingerprint off**, and it is documented. | Admin policy "require uv". |
| Real-time phishing relay | A fake site relays the identifier and shows the victim the real number | The phone shows the server host, client type and (after the GET) the requester IP/browser. "Only approve if you are signing in right now." 120 s, single use. Number matching does not stop a relay; this is stated. | Passkeys (origin-bound). |
| Enumeration | Compare answers or timing | An identical `200`. A phantom row in every non-ringable case, including ambiguous matches. Rings on the executor. Both lookups always run. `denied` has no reason. | A CI timing guard (§9). |
| Request flooding | Random identifiers | Per-IP and per-identifier limits, the 500-pending cap, a 24 h purge. Phantoms cost one row and no FCM. | Persistent limiter. |
| poll_secret theft | Logs, Referer, history | Header only, stored hashed, plus the SameSite=Strict HttpOnly cookie for web `complete`. Short life. The phone must approve. | — |
| Push forging / replay (M3) | Forge or replay an FCM message | AES-GCM with the per-device push key. A fresh `push_id` per ring, a deterministic payload per `push_id` (Task 66). Local checks on `aid`/`exp`/`push_id`/`st`. Single-use `st` checked by the server. | — |
| Doorbell nonce reuse | Re-sealing different plaintext under one push_id | D13: one push_id = one payload, with a derived `challenge_key`. | — |
| Decision replay / forgery | Re-post or alter a decision | TLS. The device signature covers the body and timestamp (300 s). `st` is single use, and the CAS makes the decision once. `decided_ts` bound. The device must belong to `account_id` and be a target. | — |
| IDOR | Another account's device or browser | The device routes check account + target → 404. Status needs the secret. | — |
| Login CSRF | The attacker's approved request completed in the victim's browser | `complete` needs JSON + a custom header (a preflight) **and** the binding cookie from the starting browser. | — |
| Malicious label | Phishing text on the phone | Extension only, a restricted charset, 40 chars. | — |
| SIM number ambiguity / squatting | One number on two accounts, or a user typing another person's number into `mobile` | ≥ 2 accounts → no-match. `accounts.mobile` is unique (`409`, rate-limited). Matching gives a squatter nothing (approval goes to their own phone). | Verify `mobile` by SMS. |
| Sensitive data in the push | `aid`, `m`, `n`, `st` | Encrypted end to end to the device (FCM sees 512-byte ciphertext). `st` and `n` are worthless without the device key and the browser's poll_secret. | — |
| Extension token leakage | Disk storage | Scopes `send`+`read`, labelled, revocable, self-revoke, ≤ 10 per account. | Short-lived tokens. |
| SSRF | — | None (no outbound URL from input). | — |
| Logging | PII | Ids truncated to 8 characters plus the outcome. Never the identifier, `n`, `st`, `m`, IP, UA or token. The audit holds metadata only. | — |
| Admin takeover | — | Admins never match. Admin login is unchanged. | — |

---

## 8. Data model and migration `0016_phone_signin` (SQLite/PG/MySQL)

```
login_requests
  id               String(32) PK          -- public request id (not a credential)
  account_id       String(32) NULL FK accounts.id ON DELETE CASCADE   -- NULL = phantom
  client           String(10) NOT NULL    -- web | extension
  label            String(40) NULL
  poll_secret_hash String(64) NOT NULL    -- SHA-256 hex
  binding_hash     String(64) NULL        -- web cookie, SHA-256 hex
  number           SmallInt   NOT NULL    -- 10..99
  via              String(6)  NOT NULL    -- email | mobile
  status           String(14) NOT NULL    -- pending|approved|awaiting_code|completed|denied|expired|cancelled|superseded
  reason           String(16) NULL        -- declined|wrong_number|not_me
  uv               Boolean    NULL
  requester_ip     String(45) NOT NULL
  requester_ua     String(80) NULL        -- family + OS summary
  rings            SmallInt   NOT NULL default 0
  last_ring_ts, created_ts, expires_ts, decided_ts, completed_ts, code_deadline_ts  Integer
  decided_device_id String(32) NULL
  INDEX (account_id, status), INDEX (status, expires_ts)
login_request_targets
  request_id  String(32) FK login_requests.id ON DELETE CASCADE
  device_id   String(32) FK devices.id ON DELETE CASCADE
  state_hash  String(64) NOT NULL         -- SHA-256 hex of st
  state_enc   LargeBinary NOT NULL        -- st, envelope-encrypted (re-sent on resend and in the device GET; purged with the row)
  mobile_enc  LargeBinary NULL            -- the expected m
  used        Boolean NOT NULL default false
  PK (request_id, device_id)
accounts  + mobile_enc LargeBinary NULL, mobile_bidx String(64) NULL UNIQUE, phone_auth_suspended_until Integer NULL
sims      + login_bidx String(64) NULL, INDEX (login_bidx)     -- backfilled from number_enc by the migration
settings  auth_settings JSON gains "phone_signin_enabled"
```

The ring and refusal counters (D9) are counted from rows in the last hour, so they survive restarts. The repo is
`LoginRequestRepo` (`create`, `get`, `transition`, `target`, `mark_target_used`, `pending_for_device`, `count_recent`,
`purge_before`). `login_bidx` uses a server-wide key, so a database-only leak does not reveal numbers. A leak of the database plus
the master key does (the E.164 space is small), as for every blind index. This is documented.

---

## 9. Test plan

**pytest**, on SQLite plus the PG/MySQL CI matrix:
- *Resolution matrix*:
  - Identifiers: email; account mobile; SIM number (local format and E.164); a SIM number on two accounts; mobile on A equal to a SIM
    on B; a SIM of a revoked device; invalid.
  - Account cases: active user with a ringable phone; no phone; phone without `phone_auth`; blocked device; admin; pending; invited;
    disabled; Google-linked (rings, completes); invited-unclaimed; suspended; over the ring cap; nonexistent.
  - Assert the identical status, keys and types. A ring happens only for "exactly one account and ringable", and only on the
    executor (a fake FCM records the thread).
- *Push*: the `auth` payload fields and size; a fresh `push_id` per ring and resend; the same `st` on resend; a byte-identical seal
  for a repeated push_id; `auth_resolved` to the losers.
- *Decision*: the §3.2 check order, one test per failure (wrong `account_id`, untargeted device, bad/used/expired `st`, wrong `mobile`,
  skewed `decided_ts`, wrong number → denied + counted); a valid body with a bad device signature → 401; two devices racing → one
  winner; replay of the same signed POST → 409.
- *TOTP*: `uv=true` → no code; `uv=false` → `totp_required`, then a code completes; a wrong code shares the lockout; a recovery code;
  the 5-min window expires; email recovery from the issued challenge. A non-TOTP account with `uv=false` → signed in.
- *Binding and limits*: no cookie → 403; wrong secret → 404; text/plain → 415; per IP, per identifier, server cap, ring cap,
  3 refusals → suspension + audit (+ email).
- *Admin / account / tokens*: toggle, `422 push_not_configured`, counts only; mobile set/clear with re-auth, `409`, encrypted at
  rest; the SIM `login_bidx` is written on register/heartbeat and backfilled; token label/scopes, `replaces_token`, cap,
  `DELETE /tokens/current`.
- *Docs*: `test_api_docs.py` and `test_icon_lint.py` pass. *Timing guard*: 200 starts for existing vs absent identifiers, a median
  difference < 5 ms. *Logs*: no PII in caplog.

**node**: `phoneflow.test.js` (all states, the TOTP branch, fake timers, backoff, the 30 s announcement), the tablist keyboard model,
and the extension tests (§6).

**Chromium (headless)**: when enabled, Phone is selected by default and the Password tab contains the form **and** the Google
button. When disabled, the markup is as today. A stub phone (a test device key) approves via the API and the page lands on `/`.
`uv=false` on a TOTP account shows the code step. No horizontal scroll at 360 px.

**Android JVM**: §5.3.

**Contract vectors** `docs/test-vectors-phone-auth.json`:
- The push key, push_id, and the sealed `auth` and `auth_resolved` doorbells (expected `p`/`i`, the plaintext JSON, the derived
  `challenge_key`).
- A decision body plus timestamp, the exact signed string `POST|/api/v1/device/auth/<rid>/decision|<sha256>|<ts>`, a fixed P-256
  public key and a signature that verifies.
- Identifier normalisation (`0412 345 678`, `DEFAULT_REGION=AU` → `+61412345678`).
- `login_bidx` with a test key.
- Sample start, status, view and complete bodies.

---

## 10. Task breakdown (S ≤ ½ day, M ≈ 1 day, L ≈ 2-3 days)

S0 lands first (the contract). A and E build against it with fakes, then integrate with the S branch.

| # | Who | Task | Size | Depends |
|---|---|---|---|---|
| S0 | S | `docs/api.md` "Phone sign-in" + doorbell types; `docs/test-vectors-phone-auth.json` and its generator (uses the Task 66 doorbell helper) | M | Task 66 |
| S1 | S | Migration `0016_phone_signin` (tables, `accounts`/`sims` columns, `login_bidx` backfill), `LoginRequestRepo` on 3 backends; SIM `login_bidx` written on register/heartbeat | M | S0 |
| S2 | S | `phoneauth.py`: resolution (exactly one account), eligibility, phantoms, per-target state, state machine incl. `awaiting_code`, caps, suspension, purge, ring executor | L | S1 |
| S3 | S | Public endpoints (`methods`, `start`, `status`, `resend`, `cancel`, `complete` with TOTP), cookie binding, limits, token issue, `DELETE /tokens/current` | M | S2 |
| S4 | S | Device endpoints (`auth/pending`, `auth/{id}`, `decision` with the §3.2 checks), `auth`/`auth_resolved` doorbells, `phone_auth` in `KNOWN_CAPS` | M | S2 |
| S5 | S | Account mobile API + Account security card | M | S1 |
| S6 | S | Admin setting, wizard step 6, counts, setup-status item, audit | S | S2 |
| S7 | S | Login tabs (Google moved into Password), `phoneflow.js`, waiting + TOTP step, icon-lint entries, node + Chromium tests | L | S3, S6 |
| S8 | S | Docs: `self-hosting.md`, `android.md` links, `acceptance-phase1.md` rows | S | S7 |
| A1 | A | `auth`/`auth_resolved` in `DoorbellProcessor` with the strict field checks, `AuthRequestStore`, vectors test | M | S0 |
| A2 | A | Notification channel + builder (redacted, Deny action, timeout, cancel on resolve/expiry/decision) | S | A1 |
| A3 | A | `ApprovalActivity` + `ApprovalViewModel` (render from the push, decoys, the optional GET, `AuthDecisionSender`, all outcomes, app-open `pending`) | L | A1 |
| A4 | A | Settings rows (approve on/off → cap; fingerprint default on, turning off needs one unlock), BiometricPrompt per API level, checklist rationale, `docs/android.md`, log hygiene | M | A3 |
| E1 | E | Node test harness + tests for the existing `client.js` | S | — |
| E2 | E | `signinflow.js` + `signin.html/js` (permission, methods, start, wait, TOTP step, complete, session resume) | M | S0, E1 |
| E3 | E | Popup entry, 401 re-prompt, Sign out, manual token kept, README | S | E2 |
| X1 | controller | Integrate, re-chain the migration, run all suites, then S25 acceptance | M | all |

---

## 11. Hardware acceptance (Samsung S25, Android 15; Chrome and Firefox on desktop)

1. Admin enables phone sign-in. The login page opens on the Phone tab. The Password tab has username/password **and** Google, and
   both work.
2. A paired S25 (the app updated, "Approve sign-ins" on by default): sign in with the account email → "Sign-in pending 47". A heads-up
   notification in < 5 s (Wi-Fi, and mobile data with Wi-Fi off).
3. Tap the notification: three distinct numbers. Tap 47 + fingerprint → the browser is signed in. A TOTP account needs no code.
4. Sign in with the S25's SIM number (if the carrier reports it) and with the account mobile field: the same result. A number
   registered on two accounts behaves like an unknown one.
5. A wrong number → refused. Three refusals → suspended for 1 h, password still works, an audit row exists.
6. "Require fingerprint" off (needs one unlock to turn off): approve without a prompt. A TOTP account is then asked for the code in
   the browser, and the code completes the sign-in.
7. Deny from the notification action: the browser says refused and the notification disappears.
8. Let it expire: the notification disappears at 2 min, the browser says "Start again", and a restart works.
9. Doze (screen off 30+ min) and the app swiped away: the ring arrives, or opening the app shows the request.
10. Notifications denied: no notification, opening the app shows the request, and the browser hint is right.
11. Two phones on one account: approve on one, and the other's notification disappears.
12. The lock screen shows only "Sign-in request".
13. An unknown email and a known account with no capable phone look identical in the browser.
14. Extension (Chrome and Firefox): sign-in tab → the token is listed under API tokens with its label, a send works, revoking it in
    the web makes the popup ask again, and Sign out revokes it.
15. `adb logcat -s GwAuth GwDoorbell` shows no number, state, IP, email or token.

---

## 12. Later

SSE for the waiting page. GeoIP on the phone. Passkeys. An admin policy "require user verification". A recent-requests list.
Verifying `accounts.mobile` by SMS. A Google-account mobile field (needs a re-auth other than a password). Persistent limiter for multi-replica.

## 13. Open questions

All questions of the first draft are answered by the user's rulings (§0). Two new ones, neither blocking (the defaults are what this
spec builds):

1. **"Approve sign-ins on this phone" default.** On for every registered phone after the app update (your rule: "existing accounts
   with already registered devices"), or off until the user turns it on? *Default: on.*
2. **Pending window for the TOTP code after a `uv=false` approval.** *Default: 5 minutes* (the same as the password flow's TOTP
   challenge).
