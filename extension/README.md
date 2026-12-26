# SMS Gateway browser extension (Chrome and Firefox, Manifest V3)

Toolbar popup: send a text or a picture message (MMS), browse conversations, read a thread and reply, open the web app. Right-click a selected
number for "Text this number".
Contact names (read-only) label the messages list and the thread title and feed the recipient suggestions on Send. They come from an
encrypted cache in this browser, refreshed when stale, on **Refresh contacts** and live while the popup is open (see *Contacts cache*).

Build: `./build.sh chrome` or `./build.sh firefox` creates `dist/<target>/` (Chrome: chrome://extensions, Developer mode, Load unpacked; Firefox: about:debugging, Load Temporary Add-on, pick manifest.json) and `dist/<target>.zip`.
Tests: `node --test tests/*.test.js` (no dependencies; Node 20+ for WebCrypto and ReadableStream).

## Sign in with your phone (OAuth 2.0 + PKCE, token tied to this browser)

Contract: `docs/superpowers/specs/2026-12-26-extension-oauth-design.md` (sections 2-4 and 9). Approval on your registered phone is
the **only** way the extension signs in, in Chrome and Firefox alike: there is no browser-window sign-in (no password or Google
page, no `identity` permission) and no pasted API token anywhere in the extension. The phone approval grants an OAuth
authorization code in place of a consent screen, and the token still comes only from `POST /oauth/token`.

The popup's **Sign in** opens `src/signin.html` in a tab (popups close on blur). It asks for the **server** (`sms.example.com` or
`https://sms.example.com`; the path and query are dropped, the host lowercased) and your **email or mobile number**. The server
must be https: `http://` is refused, localhost and private networks included. The server is remembered after sign out, so the
next sign-in tab has it filled in with the focus on the email or mobile field. Then **Sign in with your phone**:

1. Host access is requested for that server only (`optional_host_permissions`, asked at run time).
2. `src/keystore.js` makes a **new** ECDSA P-256 key pair with WebCrypto, private key `extractable:false`, and keeps the `CryptoKey`
   objects in this extension's IndexedDB (`smsgw-extension` / `keys`, keyed by thumbprint). The private key cannot be read out, not
   even by the extension. Storage keeps only the thumbprint (`base64url(sha256(65-byte public point))`). A 64-byte PKCE verifier is
   made too (S256 challenge).
3. `POST /oauth/phone/start` with `client_id=smsgw-extension`, the identifier, the `code_challenge` (`S256`), the `key_thumbprint`
   and a label such as `Chrome on Linux`. The tab shows the 2-digit number to tap on the phone, a countdown, **Resend** (after the
   cooldown; a new request for the same identifier, key and challenge, which supersedes the old one and shows a new number) and
   **Cancel** (forgets the request here; it expires on the server by itself). The request id, `poll_secret` and verifier are kept
   in `storage.session` only (memory, never `storage.local` or a URL) and wiped on completion, cancel and expiry; a reload of the
   tab during the wait picks the request up again.
4. `GET /oauth/phone/<id>/status` is polled (every `poll_interval_ms`, 2 s by default; the secret in `X-Login-Secret`) until it
   leaves `pending`. Denied, expired, cancelled or superseded show a short generic reason and **Start again** (what you typed is
   kept).
5. `POST /oauth/phone/<id>/complete` (JSON, `X-Login-Secret`). When the server asks for the authenticator code
   (`totp_required`, an approval without user verification on a two-factor account) the tab asks for it (or a recovery code); when
   the server offers it, **Email me a recovery link** ("Lost your authenticator?") posts the answer's half-login challenge to
   `/api/v1/auth/login/totp/email-recovery`. The answer is an authorization code, never a token.
6. `POST /oauth/token` with the code, the verifier, `redirect_uri: "urn:smsgw:phone"` and the public key, signed with the new key
   (`X-Key-Timestamp`, `X-Key-Signature` over `POST|/oauth/token|sha256hex(body)|ts`). The answer must be `token_type: "key-bound"`
   with our thumbprint. `storage.local` then holds `{server, token, token_id, bound: true, thumbprint}`; the contact cache is wiped,
   a previous token is revoked (best effort, with its own key's proof) and its key deleted.

Every server-shape assumption of steps 3-6 (paths, bodies, answer fields, error wording) is in `src/phoneoauth.js`, so it can be
adjusted in one place.

Every request carries `X-Key-Timestamp` (unix seconds) and `X-Key-Signature` (base64url raw `r||s`) over
`METHOD|<path>[?<query>]|sha256hex(body)|<ts>`; a config without a key binding makes no request at all. A copied token is useless
without this browser's key. Answers: `401 key_proof_skew` shows "Your computer's clock is off by more than 5 minutes" (the token is
kept); `401 key_proof_required` / `key_proof_invalid` (or the key is gone) drop the token and the key and offer sign-in with "This
browser's key no longer matches the token. Sign in again."; `403 extension_token_route_not_allowed` / `extension_token_origin` show
"This token cannot do that."; any other `401` ends the session ("Your session ended. Sign in again."). Extension tokens only reach the
server's allow-list (send text and picture messages, stage a picture with `POST /api/v1/attachments`, read messages and conversations,
read contacts and devices, `DELETE /api/v1/tokens/current`); `tests/allowlist.test.js` checks that the extension calls nothing else
(besides the public sign-in routes above).

Settings show "Signed in, tied to this browser (key XXXXXXXX)". **Sign out** revokes the token with its proof, then forgets the token,
its id and the key, but remembers the server: the next sign-in tab has it filled in. Keys left by an abandoned sign-in are pruned
when the sign-in tab opens. The token, poll secret, verifier, code and signatures are never logged or shown.
Limit, stated plainly: code running inside this browser profile can still ask the browser to sign; it cannot copy the key elsewhere.

Requests use `Authorization: Bearer` with host permission and `credentials: "omit"`, so no CORS or cookie is involved. Both manifests use
`optional_host_permissions` (Firefox 128 or newer; `optional_permissions` for hosts is deprecated there and invalid in Chrome).
`src/sanitize.js` is a copy of the web app's display sanitiser (a test keeps them identical).

## Contacts cache, Refresh contacts and live updates

Contract: section 8 of the same spec. Code: `src/contactcache.js` (cache), `src/live.js` (stream reader), `src/keystore.js` (the key).

**What is stored.** `storage.local` key `contacts_cache` = `{v, etag, fetched, iv, ct}`. Only the version, the first page's ETag and
the fetch time are plaintext (plus the IV). `ct` is AES-256-GCM over the minimal list `[{name, numbers: [{number}]}]` and the page
cursors/ETags needed for conditional requests; ids, notes, device ids, number labels and sync states from the server are dropped
before anything is written. The AES key is a WebCrypto `CryptoKey` made with `extractable: false` and kept in the same IndexedDB
store as the signing key (`smsgw-extension` / `keys`, id `aes:contacts`); it cannot be exported, not even by the extension. Every
write uses a fresh random 96-bit IV, and the additional authenticated data is `<server origin>\n<token id>`, so the blob only opens
for this profile and this sign-in. A damaged, foreign, tampered or undecryptable cache is treated as empty (never an error in the UI),
and then its ETag is not sent either. Nothing about contacts goes to `storage.sync`, `localStorage`, the console or error messages.

**Loading.** Opening the popup shows the cached names at once. If the cache is 10 minutes old or more it is revalidated with
`If-None-Match` (a `304` only moves the fetch time; a `200` replaces it). The popup never downloads the whole book on open.
Books over 1000 contacts are paged: each page is revalidated with its own ETag, and pages after a changed page are fetched again.

**Refresh contacts** (the &#8635; button in the header, so it is there on the Send tab and the Messages list) forces the same
conditional fetch. It only re-reads the server's copy; it does not ring the phone. While it runs it is disabled with
`aria-busy="true"`; the status line then says `Contacts updated <time> (N)`, `Contacts are up to date`, `No contacts synced yet from
your phone` (the server has no contacts and no phone has completed a sync) or a short error.

**Live.** While the popup is open it holds `GET /api/v1/events`, read with `fetch` + `ReadableStream` (the browser's own SSE client
cannot send the key-proof headers; the proof covers `GET|/api/v1/events|<empty body hash>|ts` at connect time). For extension tokens
the server sends only `contacts.synced` and `contacts.changed` (plus `ping`/keepalive comments). Either event triggers an immediate
conditional refresh and the open list, thread title and suggestions are relabelled in place; `contacts.changed` with
`reason: "forgotten"` wipes the cache first. A reconnect also refreshes once (events may have been missed). Reconnects back off
1 s, 2 s, 4 s ... capped at 60 s with jitter (reset after a connection that lasted 30 s); a stream silent for 45 s is reopened.
`401`, `403` (`extension_token_route_not_allowed`, an older server) and `404` mean "live updates unavailable": the popup stops trying
and everything else, including the button and the 10-minute rule, keeps working. The stream is aborted on `pagehide`/`unload`, on
sign out and when the token is dropped. Nothing runs in the background (MV3 service workers do not hold streams); a closed popup
catches up on the next open via the 10-minute rule.

**Wiped** (data and AES key) on sign out, on a plain `401` or a key mismatch (the token is dropped), on `contacts.changed`
`forgotten`, and on every new sign-in (which covers a change of server; the old blob could not be opened with the new token id anyway).
A refresh that finishes after a wipe, or after a sign out or sign-in in another extension page, writes nothing.

**Honest limit.** Contacts in use are plaintext in the popup's memory while it is open. The at-rest encryption protects against
copying the profile's files and against backups; it does not protect against code running inside the same browser profile, which can
ask the browser to decrypt just as the extension does.

## Pictures (MMS)

Roadmap E1 steps 1-2. Code: `src/pictures.js` (pure: checks, sizing, summary, the message body, error sentences), `client.uploadPicture`,
the compose glue in `src/popup.js`. Tests: `tests/pictures.test.js`, `tests/popup-pictures.test.js`, `tests/bound.test.js`.

**Adding pictures**, on the Send tab and in a thread's reply box alike:

- **Attach picture** (&#128206;): a file picker for JPEG, PNG, GIF and WebP, several at once.
- **Paste picture from clipboard** (&#128203;): `navigator.clipboard.read()` on the click. The browser may ask for permission. When it
  refuses, or has no `read()` (some Firefox versions), the popup says to click in the message box and press **Ctrl+V** instead.
  This is how a capture copied by the ImageTools extension ("Copy") gets here. No `clipboardRead` permission is requested, so
  installing or updating the extension shows no new warning.
- **Ctrl+V** of a picture anywhere in the popup (the `paste` event; text pastes are left alone) and **drag and drop** of picture files
  onto the Send tab or the thread. A file dropped anywhere else in the popup is ignored, so the popup never navigates to it.

Only the server's MMS picture types are accepted (`image/jpeg`, `image/png`, `image/gif`, `image/webp`), at most 10 per message
(`MMS_MAX_ATTACHMENTS`, its default). HEIC, video, audio and other files get a short message and are not added.

**Shrinking** uses the web app's rules, copied from `server/smsgw/web/static/mmsfit.js` and `attachmodel.js`. `tests/pictures.test.js`
runs both copies on the same inputs and expects the same answers. The limit is the chosen phone's carrier limit for the chosen SIM, from
`GET /api/v1/devices` (`sims[].mms_max_bytes`; 300 KiB when the phone did not report one). On the Send tab that is the phone and SIM
under Advanced; in a reply it is the account's default phone. The budget is that limit minus the UTF-8 text, minus 2 KiB of estimated
MMS overhead, minus the other pictures. JPEG, PNG and WebP are always redrawn on a canvas and re-encoded as JPEG (EXIF and GPS go with
it): longest side 1600, 1280, 1024, 800, then 640 px, never upscaled, at quality 0.85 then 0.6. The first result inside the budget wins.
A GIF is sent as it is when it fits, otherwise it is refused (re-encoding would lose the animation).

Each picture shows as a thumbnail with a **Remove picture** button (&times;), with a summary such as `2 pictures, 295 KB of 586 KB (Main
carrier limit)` that turns red when over. **Send** (or Ctrl+Enter) refuses with the reason when a picture is still being prepared, when the
total is over the limit, or when the chosen phone does not advertise `mms_send`. Otherwise it uploads each picture with
`POST /api/v1/attachments`: the raw bytes, `Content-Type` the picture's type, `X-Filename` percent-encoded, and the key proof over
`sha256` of exactly those bytes. Then `POST /api/v1/messages` sends `{to, text, attachments: [ids], device_id?, sim?}` (the text may be
empty; no subject). While this runs the Send button, Attach, Paste and the remove buttons are disabled and the list is `aria-busy`. The
status line says `Sending N pictures…`, then `Picture message queued for sending.`, and the box is cleared.

Pictures are uploaded only on Send, so a picture removed before Send never reaches the server. If the message is then refused, the
uploaded copies are kept for the next Send (not uploaded twice), unless the server says `unknown_attachment` (expired), in which case
they are uploaded again. The extension cannot delete a staged upload (that route is not on its allow-list): a picture removed after a
failed Send stays on the server until `MMS_STAGED_TTL_S` (24 h) and counts toward the account's attachment quota until then.

**Messages**: `device_lacks_mms` (or a phone without `mms_send`) says that the phone cannot send pictures yet and to turn on
**MMS sending (Beta)** in the app's Settings on the phone. There are also short messages for `mms_disabled` (switched off on the server),
too large (`mms_too_large`, `payload_too_large`, a picture that cannot shrink enough), `too_many_attachments`, an unsupported type or
`type_mismatch`, HEIC, an unreadable picture, `quota_exceeded` and `429` (wait a minute).

**Needs a real browser**: the canvas encode (`createImageBitmap` + `toBlob`), the clipboard permission prompt (Chrome) and
`clipboard.read()` support (Firefox), and the drag and drop events. The tests drive these through fakes.
