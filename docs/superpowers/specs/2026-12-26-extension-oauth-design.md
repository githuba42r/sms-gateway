# Browser-extension registration: OAuth 2.0 authorization code + PKCE, with a browser-bound token

Date 2026-12-26. Adds to `2026-12-25-phone-auth-design.md` (D18, the extension sign-in) on the user's request:
*"the browser extensions use oauth2 pkce implementation to register with a server to generate and retrieve an extension only API
token and ensure that the token is registered only to the browser that initially registered it"*.

## 1. Goal and the two properties

1. **Registration by OAuth 2.0 authorization code with PKCE (RFC 7636, S256 only, RFC 8252 browser flow).** The extension opens the
   server's authorize page in a browser window (`identity.launchWebAuthFlow`). The user signs in with whatever the server offers
   (password, Google, phone approval, TOTP: the normal sign-in) and approves one consent screen. The extension receives a one-time
   code on its own redirect URL and exchanges it, with the PKCE verifier, for an **extension-only API token** (scopes `read`,
   `send`; never `admin`; label `Browser extension (<label>)`). No password, TOTP code or phone number ever reaches the extension.
2. **The token is usable only from the browser that registered it (sender-constrained, like RFC 9449 DPoP).** The extension creates
   a **non-extractable** ECDSA P-256 key pair (WebCrypto, stored in the extension's IndexedDB; the private key cannot be read out,
   even by the extension). The public key is bound to the authorization code and then to the token. Every API request made with
   such a token must carry a signature from that key. A copied token (from storage, a backup, a log, a proxy) is useless without the
   private key, which cannot leave the browser profile that generated it. *Limit, stated honestly:* code running inside the same
   browser profile (malware, a malicious extension with the same origin access) can still ask the browser to sign; it cannot copy
   the key or the token elsewhere. Revocation stays: the user can revoke the token under Account > API tokens at any time.

Anti-goals: no client secret (an extension cannot keep one), no refresh tokens (the token is long-lived and revocable, as today),
no OpenID Connect, no dynamic client registration, no second token model. Existing API tokens (curl, scripts) stay unbound and
unchanged.

## 2. Constants

| Name | Value |
|---|---|
| `client_id` | the literal `smsgw-extension` (one public client) |
| Allowed `redirect_uri` | `https://<32 chars a-p>.chromiumapp.org/<path>` (Chrome, Edge) or `https://<16-64 hex>.extensions.allizom.org/<path>` (Firefox), path `[A-Za-z0-9_/-]*`. Anything else: `400` page, never a redirect. The `redirect_uri` of `/oauth/token` must equal the one used at authorize, exactly. |
| `code_challenge_method` | `S256` only (`plain` refused). `code_verifier` 43-128 chars `[A-Za-z0-9._~-]`. |
| Code | 32 random bytes base64url, stored as SHA-256 only, **single use**, valid **60 s**. |
| Token | `smsgw_...` exactly as `TokenService.issue_token_ex` makes it, scopes `{"read","send"}`, `device_id` None, plus `bound_key`. At most 10 live extension tokens per account (the oldest is revoked, as in phone sign-in). |
| Key | ECDSA P-256, SHA-256. Public key = the 65-byte uncompressed point (`04‖X‖Y`), base64url, no padding (`crypto.subtle.exportKey("raw", pub)`). `key_thumbprint` = base64url(SHA-256(those 65 bytes)). Signatures are raw `r‖s` (64 bytes, WebCrypto's format), base64url, no padding. |
| Skew | request timestamps within ±300 s (same as devices). |

## 3. Server contract

### 3.1 `GET /oauth/authorize` (web page, session)

Query: `response_type=code`, `client_id`, `redirect_uri`, `state` (1-256 chars, echoed back), `code_challenge`, `code_challenge_method=S256`,
`key_thumbprint` (43 chars base64url), `scope` (optional, must be a subset of `read send`; default both), `label` (optional, 1-40 chars
`[A-Za-z0-9 ._()-]`, shown on the consent page and used in the token label). A bad `client_id` or `redirect_uri` renders an error page and
**never redirects**; any other bad parameter redirects to the (valid) `redirect_uri` with `error=invalid_request&state=...`.

Not signed in: redirect to `/login?next=<this URL>` (login must honour a same-origin `next` path-and-query only; reject anything else).
A signed-in **admin** gets the standard `admin_cannot_use_user_features` page (admins manage the server only). Otherwise the consent page:
"Allow *Browser extension (label)* to send and read your messages? It is tied to this browser. You can revoke it under Account >
API tokens." Two icon-only-style buttons per the project's button rule (Allow, Deny), a CSRF-protected `POST /oauth/authorize` carrying a
server-signed, 5-minute hidden copy of the request parameters (no re-trusting of client-edited values). Strict CSP, no inline script,
`Cache-Control: no-store`, `X-Frame-Options: DENY` (no clickjacking of the consent).

### 3.2 `POST /oauth/authorize` (session + CSRF)

Allow: create the code row, redirect `302` to `redirect_uri?code=<code>&state=<state>`. Deny: `redirect_uri?error=access_denied&state=<state>`.
Rate limit 20/min per account. Audit `oauth.authorize` (account, label; never the code) on allow.

### 3.3 `POST /oauth/token` (public, no CSRF, no session)

JSON body: `{"grant_type":"authorization_code","code","code_verifier","redirect_uri","client_id","public_key"}`. Headers
`X-Key-Timestamp: <unix s>` and `X-Key-Signature: <b64url(sign(public_key_private, "POST|/oauth/token|" + sha256hex(raw body) + "|" + ts))>`
(proof of possession of the private key at redemption). Server steps, in one transaction, failing generically
(`400 {"error":"invalid_grant"}` for every code/verifier/redirect/key mismatch, never saying which):
code exists, unexpired, unused; atomically mark it used; `redirect_uri` equals; `base64url(sha256(code_verifier)) == code_challenge`
(constant time); `sha256(public_key bytes)` equals the stored `key_thumbprint`; the proof signature verifies with `public_key` and is
fresh and not replayed. Then issue the token with `bound_key = public_key` and return
`200 {"access_token":"smsgw_...","token_type":"key-bound","scope":"read send","token_id","label","key_thumbprint"}`, `Cache-Control: no-store`.
**Code reuse** (a second redemption of a used code) revokes the token that code produced and answers `invalid_grant` (RFC 6749 §10.5).
Rate limit 30/min per IP (`429` + `Retry-After`). Audit `oauth.token.issue` (account, token_id, thumbprint prefix 8) and `token.bound`.
Errors: `400 invalid_request` (malformed JSON/fields), `400 invalid_grant`, `400 unsupported_grant_type`, `401 invalid_client` (wrong `client_id`).

### 3.4 Using a bound token (all `/api/v1/*` token routes)

A token with `bound_key` is accepted **only** with `Authorization: Bearer <token>` **and** `X-Key-Timestamp` and `X-Key-Signature` over
`METHOD|<path>[?<query>]|sha256hex(body)|<ts>` (`<path>[?<query>]` = the request target exactly as sent on the wire, still percent-encoded (what `fetch` sends),
without a trailing bare `?`; the server reads it from `REQUEST_URI`/`RAW_URI` and falls back to the decoded path re-encoded like `encodeURIComponent`; body = raw bytes,
empty body = sha256 of nothing). Failures: `401 {"error":"key_proof_required"}` (no proof headers), `401 {"error":"key_proof_invalid"}`
(bad signature, replay of an identical signature inside the window, malformed), `401 {"error":"key_proof_skew"}` (timestamp outside ±300 s). The proof is
checked **after** the bearer hash matched, so these codes reveal nothing to someone without a valid token. Replay memory reuses `SeenSignatures`
(key = token id + signature). The existing session/CSRF and scope rules are unchanged; a bound token never works as a session cookie and has
no way to be unbound or re-bound. `DELETE /api/v1/tokens/current` needs the proof too.

### 3.5 ~~Phone-approved sign-in also yields a bound token~~ (superseded, see §7)

Phone-approved sign-in no longer issues extension tokens at all: `client=extension` is refused like any unknown client (`422 bad_client`).
A user can still approve on the phone *inside* the OAuth flow, because the authorize page sends a signed-out browser to the normal `/login`
page, whose Phone tab is phone-approved web sign-in.

### 3.6 Storage, API views, UI

Migration `0020_extension_oauth`: `api_tokens.bound_key` (text, nullable); new table `oauth_codes` (`id`, `code_hash` unique, `account_id`, `code_challenge`,
`key_thumbprint`, `redirect_uri`, `label`, `scopes`, `state_hash`? no: the state is never stored, `expires_ts`, `used_ts`, `token_id` nullable, `created_ts`).
Expired/used rows are purged opportunistically (> 1 day). Account token list (`GET /api/v1/tokens`, the web Account > API tokens page): each token gets
`"bound": true|false` and, when bound, `key_thumbprint` (first 8 chars shown); the page shows a "Tied to a browser" badge. Admin views never show tokens.
Settings: none (always available). Docs: `docs/api.md` (`/oauth/*`, bound tokens, proof headers), `docs/self-hosting.md` (reverse proxy must pass `/oauth/*`
unchanged), a short section in `extension/README.md`.

## 4. Extension contract (MV3, Chrome + Firefox)

- Manifest: add permission `identity`. (No new host permissions: the server origin is already requested at run time.)
- `src/keystore.js`: `getOrCreateKey()` returns `{privateKey, publicRaw (b64url), thumbprint}`; the pair is generated with `extractable:false` for the private key and kept in
  IndexedDB (`smsgw-extension` / `keys`). `sign(bytes)` returns b64url raw `r‖s`. A new key pair is created for every registration (a re-registration never reuses an old key).
- `src/oauth.js` (pure, testable): `newVerifier()` (64 random bytes b64url), `challengeFor(verifier)`, `newState()`, `authorizeUrl(...)`, `parseRedirect(url, state)` (checks `state`, returns `{code}` or `{error}`), `proofHeaders(method, pathWithQuery, bodyBytes, signFn, now)`.
- Sign-in tab (`signin.html`): a primary **Sign in with your account** action (OAuth) above the existing phone approval and token entry. It runs `launchWebAuthFlow({url, interactive:true})`
  with `redirect_uri = identity.getRedirectURL()`, then `POST /oauth/token`, stores `{server, token, token_id, bound:true, thumbprint}` in `storage.local`, and (best effort) revokes the previous token.
  Phone-approved sign-in sends `public_key` and the proof (3.5).
- `client.call`: when the stored config has `bound:true`, every request adds `X-Key-Timestamp` / `X-Key-Signature`. `key_proof_*` 401s are **not** "session ended": `key_proof_skew` shows "Your computer's clock is off by more than 5 minutes"; `key_proof_required|invalid` show "This browser's key no longer matches the token. Sign in again" and offer sign-in (the token is dropped).
  A plain `401` still clears the token as today.
- Options page shows "Signed in, tied to this browser (key <thumbprint prefix>)". Sign out revokes (with proof) and deletes the key.
- Never log or display the token, verifier, code or signature.

## 5. Test plan

Server: authorize (all parameter failures, no redirect on bad redirect/client, admin refused, login `next` round trip, CSRF, forged/edited hidden params), consent allow/deny, token exchange happy path,
every `invalid_grant` cause (wrong verifier, reused code + token revoked, expired, other redirect, wrong key, stale/replayed proof, `plain` method), bound-token use (no proof, wrong key, replay, skew, good),
phone-path binding, token list shows `bound`, 10-token cap, rate limits, audit rows (no code/token/verifier in logs or audit), migration up on SQLite/PostgreSQL/MariaDB, IDOR/role matrix entries for the new routes,
`docs/api.md` route coverage test. Shared test vectors file `docs/test-vectors-extension-oauth.json` (a fixed P-256 key, verifier -> challenge, request -> signing string -> signature) consumed by the
server tests and the extension tests (same pattern as the other `docs/test-vectors-*.json`). Extension: pkce/challenge vectors, `parseRedirect`, proof header construction, `client.call` adds proofs and maps the new
401 codes, keystore with a fake `crypto.subtle`/IndexedDB, signin flow reducer.

## 6. Amendment (user, 2026-12-26): extension tokens are a separate kind with a tiny API surface

*"separate the extension token from api tokens, 2 tabs on the api tokens page, extension tokens always restricted to use from an extension as best as possible; the extension API should only allow sending and receiving messages and syncing contacts for the purposes of sending a message or reporting the name associated with a number for the messages list."*

**6.1 Kind.** `api_tokens.kind` (`'api'` default | `'extension'`, NOT NULL) in migration 0020. Every token minted by the OAuth flow (§3.3) is `extension` (the only source, §7); `POST /api/v1/tokens` (the form on the web page) and every other path mint `api` only (a request body cannot ask for `extension`). The migration marks existing tokens whose label starts `Browser extension (` as `extension`. `GET /api/v1/tokens` returns `kind` on each row and accepts `?kind=api|extension`.

**6.2 ~~Phone path requires the key~~** (superseded by §7: the phone path issues no extension tokens; there are no legacy unbound extension tokens).

**6.3 Route allow-list (deny by default), enforced in ONE place** (the token-auth resolution used by every `/api/v1` route; not per-route decorators), after the token is verified and before the route runs. An `extension` token may call exactly:

| Method + route | Why |
|---|---|
| `POST /api/v1/messages` | send an SMS, or (roadmap E1) an MMS of text + `attachments`; a body with a `subject` is `403` |
| `POST /api/v1/attachments` | (roadmap E1) stage one picture, raw body, the proof over its bytes; `?thumb_of=` is `403` |
| `GET /api/v1/messages`, `GET /api/v1/messages/<id>` | read a conversation, check a job |
| `GET /api/v1/conversations` | the messages list |
| `GET /api/v1/contacts` (incl. `?q=`, `cursor`, `limit`) | read-only: names for numbers and recipient suggestions |
| `GET /api/v1/devices` | the Send tab's device / SIM choice (read-only) |
| `DELETE /api/v1/tokens/current` | sign out |

Everything else answers `403 {"error":"extension_token_route_not_allowed"}` (tokens list/create/revoke other tokens, webhooks, device changes, pairing, contact writes and
contact-sync doorbells, attachment downloads and deletes, message delete/star/mark-read, account, admin, SSE, search, security). The extension token's scopes stay `read`+`send`; the allow-list is
in addition. A matrix test walks **every registered `/api/v1` route and method** and asserts allowed = exactly the table above (so a new route is denied until added on purpose).

**6.4 Extension-only use, as best as possible.** (a) Key binding (§1.2) is the main control and is mandatory for every new extension token. (b) Origin check: when an extension token is
presented with an `Origin` header whose scheme is not `chrome-extension://` or `moz-extension://` (a web page's JavaScript, any `https://` or `http://` origin), the request is refused
`403 extension_token_origin`. A missing `Origin` is not refused by this check (non-browser clients can set or omit anything; the key proof is what stops them). (c) Extension tokens
never work as, or alongside, a session cookie, and are never accepted on the web UI routes. Document plainly that (b) is defence in depth, not a security boundary.

**6.5 Web UI: the API tokens page gets two tabs** (ARIA tablist, keyboard arrows, the project's button rules): **API tokens** (the create form + the list of `kind=api`) and
**Extension tokens** (list of `kind=extension`, revoke only, no create form; text: "Created when you sign in from the browser extension. Each one is tied to one browser and can only send
messages, read messages and contact names. Revoke it to sign that browser out."; columns: label, tied-to-browser badge, created, revoke). Revoked tokens are not listed in either tab
(already done on this branch: `tokens.js` filters `revoked`). The tab choice is remembered per viewer only (try/catch around localStorage).

**6.6 Extension side.** Nothing new is requested of the server beyond §6.3. The extension must work entirely inside the allow-list (it uses messages, conversations, contacts, devices, tokens/current only). The options page's
manual "API token" entry stays (it is an ordinary unrestricted API token the user pasted; label it "API token (not restricted to the extension)"). The popup shows `extension_token_route_not_allowed`/`extension_token_origin` as "This token cannot do that."

## 7. Rulings (user, 2026-12-26, after §6): OAuth is the only source of extension tokens; no legacy

1. **OAuth only.** The `client=extension` branch of phone-approved sign-in is removed (`POST /api/v1/auth/phone/start` with `client=extension`
   is `422 bad_client`, like any unknown client; `label` and `replaces_token` are gone; web phone sign-in is unchanged). §3.5 and §6.2 are
   superseded. Phone approval stays available inside the OAuth flow through `/login` (Phone tab). The extension has no phone sign-in and no
   manual token entry.
2. **No legacy tokens** (nothing is in production). A `kind=extension` token without `bound_key` never authenticates (`401`). Migration 0020 sets
   `kind='api'` on every existing row and revokes the tokens labelled `Browser extension` / `Browser extension (...)` that the earlier phone path
   issued. No "legacy / not tied to a browser" text anywhere.
3. **Contacts** stay read-only for the extension exactly as the §6.3 allow-list says (`GET /api/v1/contacts`, used automatically for names and
   typeahead).
4. **Signing string path** (interop with the extension): `<path>[?<query>]` is the raw request target as sent, still percent-encoded (§3.4).


## 8. Amendment (user, 2026-12-26): contacts are cached, refreshed and pushed

*"contacts should be loaded and cached, not loaded each time the extension is opened, stored securely as best as possible; the server should also cache and periodically update the contacts list; a refresh button in the extension; the Android app should publish contact updates to the service in near real time, and ping the extension if possible (SSE)."* Three parts; the Android part is Task 76-android (WorkManager content-URI trigger, separate branch).

**8.1 Server: periodic refresh.** The server already keeps the synced book (encrypted) and serves it with `ETag`/`304`. Add a scheduler job: for every active device that uploads contacts (contacts sync enabled and capable, i.e. it has completed a sync before) whose `last_complete_ts` is older than `CONTACTS_REFRESH_S` (default 21600 = 6 h; `0` disables), ring the existing `contacts` doorbell at most once per interval per device (jittered, bounded batch per tick, skipped for devices that are blocked/unreachable, no ring while one is outstanding). Setting documented in `docs/self-hosting.md` and `.env.example`. An administrator-visible metric is only a count in the audit/log line (never names or numbers).

**8.2 Server: SSE for extension tokens.** Add `GET /api/v1/events` to the extension allow-list (§6.3) **with a server-side event filter**: an extension token receives only `contacts.synced` and `contacts.changed` events (no message, job or device events). The connection needs the key proof like any request (proof over the request line at connect time; the stream then runs as long as the server's normal stream limits allow; the existing per-account/per-IP caps apply). Because `EventSource` cannot send headers the extension reads the stream with `fetch` + `ReadableStream`. The matrix test of §6.3 is updated.

**8.3 Extension: encrypted persistent cache.**
- Contacts are stored in `storage.local` **only as ciphertext**: AES-256-GCM with a non-extractable key generated in the extension's IndexedDB (same keystore module as the signing key; a fresh 96-bit IV per write; AAD = server origin + token id). The key cannot be exported, so the stored blob is useless outside this browser profile and this registration. Stored fields: the ETag, the fetch time, and the minimal list `{name, numbers[]}` (no notes, ids, device ids, labels beyond what display needs).
- Loading: on popup open use the cache immediately (no network wait), then if the cache is older than 10 minutes revalidate with `If-None-Match` (a `304` just bumps the fetch time). A **Refresh contacts** icon button (aria-label and title "Refresh contacts", busy state, shows "Last updated <time> - N contacts" as its tooltip text/status line) forces a conditional fetch; it does not ring the phone (it only re-reads the server's copy). If the server's copy has no sync yet, say so in one short line.
- Live: while the popup is open it holds the SSE stream of 7.2; a `contacts.synced`/`contacts.changed` event triggers an immediate conditional refresh (names in the open list/thread and the typeahead update in place). The stream is closed when the popup closes; nothing runs in the background (MV3 service workers do not hold streams), so a closed extension catches up on next open via the 10-minute revalidation. (Background alarms are not used.)
- Wiped on sign out, on a `401`/key mismatch drop, on `contacts.changed` with reason `forgotten`, and when the server URL changes. No contact data goes to `storage.sync`, `localStorage`, logs or the console.
- Honest limit (document it): data in use is plaintext in the popup's memory; the at-rest protection is against profile-file copying and backups, not against code running inside the same browser profile.

**8.4 Tests.** Server: scheduler job (due/not due, disabled, outstanding ring, jitter bound, no names in logs), SSE filter for extension tokens (only the two event types reach it, others never), matrix updated. Extension: cache encrypt/decrypt round trip with a fake `crypto.subtle`, ciphertext contains no plaintext name/number, AAD mismatch fails, staleness rule, 304 handling, refresh button states, SSE parser (chunk boundaries, keepalive comments, reconnect with backoff, abort on close), wipe-on-signout.

## 9. Amendment (user, 2026-12-26): approve on the phone from inside the extension, still OAuth 2.0 + PKCE

*"the firefox extension does not ask for the mobile number and request the authorization on the mobile?"* The user expects: enter the server and an email or mobile number in the extension, approve on the registered phone (number matching), done — no browser window. This does not reopen §7 (OAuth is the only source of extension tokens): the phone approval **replaces the consent screen** as the way the authorization code is granted (the pattern of OpenID CIBA / the OAuth device grant), and the token still comes out of `POST /oauth/token` with the PKCE verifier and the key proof. The browser-window flow of §3 stays as the secondary route ("Sign in with a password or Google in a browser window").

**9.1 Server (reuse the web phone sign-in machinery in `smsgw/phoneauth.py`; no second copy of the doorbell, number matching, `uv`, TOTP or rate-limit logic).** Three public routes (no session, no CSRF, no token):
- `POST /oauth/phone/start` body `{"client_id":"smsgw-extension","identifier","code_challenge","code_challenge_method":"S256","key_thumbprint","label"?}` (same validation as §3.1: label 1-40 chars, thumbprint 43 chars). Same anti-enumeration behaviour as `POST /api/v1/auth/phone/start` (unknown / ineligible identifiers get an indistinguishable phantom answer, same rate limits and caps, admins and accounts without a ringable phone behave as there). The login request is stored with client `oauth` plus challenge, thumbprint and label. Answer shape = the existing start answer (`request_id`, `poll_secret`, `number`, `expires_in`, resend info), so the extension's old UI logic carries over.
- `GET /oauth/phone/<request_id>/status` (poll secret in the `X-Login-Secret` header, exactly as the web flow) with the same status vocabulary (pending, approved, denied, expired, totp_required ...).
- `POST /oauth/phone/<request_id>/complete` (poll secret header; optional TOTP / recovery code body exactly as the web flow). When approved and any second factor is satisfied (including the §3 rule that approval with `uv=true` counts as the second factor) it returns `200 {"code","expires_in"}`: an **authorization code** of §2 (single use, 60 s, hash stored) bound to the challenge, thumbprint, label, the account, scopes `read send`, and the redirect sentinel `urn:smsgw:phone`. No token is issued here.
- `POST /oauth/token` accepts such a code with `redirect_uri` equal to `urn:smsgw:phone` (exact match as for any code); everything else in §3.3 is unchanged (PKCE, key proof, one-time use, reuse revokes, 10-token cap, audit `oauth.token.issue` with `via=phone`).
- Audit `oauth.phone.start|approve|deny` with request ids truncated to 8 chars, never identifiers, numbers or codes. The §6.3 allow-list is unaffected (these routes need no token; extension tokens still get 403 on them, as on all non-allow-listed routes). Add the three routes to `docs/api.md` and to the role / CSRF matrices as public routes.
- The existing web phone sign-in is untouched and still refuses `client=extension`.

**9.1a Ruling (user, 2026-12-26) and implementation notes.** *Every extension token must be authorised on the registered phone.*
The browser-window route is **removed**: `GET/POST /oauth/authorize`, the consent and error pages, the signed hidden copy of the
request and the chromiumapp.org / extensions.allizom.org redirect allow-list are gone (§3.1, §3.2 and the secondary route of §9 and
§9.2 are superseded); `/oauth/token` accepts only phone-grant codes, `redirect_uri` exactly `urn:smsgw:phone`; the shared vectors
file no longer has `redirect_uris` and its token case uses the sentinel. As implemented: the login request stores client `oauth`,
the phone is told `client: "extension"` (what the Android app already displays as "Browser extension (label)"); a request of one
kind is `404 not_found` on the other kind's routes; `POST /oauth/phone/<id>/cancel` is added (the web flow has one; Resend is a
new start, which supersedes the older request); start answers `401 invalid_client` / `400 invalid_request` for bad OAuth fields
and `422 invalid_identifier` as the web; `complete` may add `recovery_codes_remaining`; a request awaiting the TOTP code completes
once two-factor was turned off since (the emailed recovery link reached from the extension's TOTP step), for web and oauth alike.
Migration `0022_oauth_phone_grant` adds `login_requests.code_challenge` / `key_thumbprint`.

**9.2 Extension.** The sign-in tab shows the server field (https only, remembered after sign out), an **email or mobile number** field, and the primary action **Sign in with your phone**. It generates the PKCE verifier/state and the browser-bound key as in §4, calls `/oauth/phone/start`, then shows the matching number, the countdown, Resend and Cancel and polls `status` (poll secret kept in `storage.session` only), asks for the authenticator code when `totp_required` (with the existing "lost your authenticator" email-recovery link when the server offers it), calls `complete`, then exchanges the code at `/oauth/token` and stores `{server, token, token_id, bound:true, thumbprint}` exactly like the browser-window flow. A secondary link, **Use a password or Google in a browser window**, runs the §3 authorize flow (it may prefill the identifier with `login_hint` if the server supports it; not required). The earlier phone sign-in UI and state machine (`signin.js`, `signinmodel.js`, their tests) were removed in commit 728ecf0 of `feature/extension-oauth-ext`: recover them from history (`git show 728ecf0^:extension/src/signin.js`, etc.) and adapt them to the new endpoints and to the OAuth exchange, rather than rewriting.

**9.2a Ruling (user, 2026-12-26, after 9.2): the browser-window route is removed.** The extension connection must always be authorised on the registered phone, in Chrome and Firefox; there is no "Use a password or Google in a browser window" action and no "Use an API token" option anywhere in the extension. The `identity.launchWebAuthFlow` flow, `authorizeUrl` / `parseRedirect` / `flowError` and the redirect-URI handling are deleted from the extension and the `identity` permission is dropped from both manifests (permissions: `storage`, `contextMenus`). The only sign-in is: server (https, remembered) + email or mobile -> phone approval with number matching -> code -> `POST /oauth/token` (`redirect_uri` `urn:smsgw:phone`, PKCE, key proof). The server's `/oauth/authorize` page (section 3) is not used by the extension. Resend is a new `start` for the same identifier, key and challenge (no resend route), and Cancel only forgets the request in the extension (no cancel route).

**9.3 Tests.** Server: start phantom/real parity, status/complete happy path with a signed phone decision, `uv=false` asks for TOTP and `uv=true` skips it, deny/expiry, secret required, wrong-secret, rate limits, the code redeemed only with the sentinel redirect and the right verifier/key, a browser-flow code refused with the sentinel and vice versa, no token in `complete`, audit has no identifiers. Extension: the state machine (form, starting, waiting with number, countdown, resend, TOTP, failed, done), request bodies and headers against fakes, the key proof on `/oauth/token`, the server URL remembered after sign out, https only.
