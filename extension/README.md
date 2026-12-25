# SMS Gateway browser extension (Chrome and Firefox, Manifest V3)

Toolbar popup: send a text, browse conversations, read a thread and reply, open the web app. Right-click a selected number for "Text this number".
Contact names (read-only) label the messages list and the thread title and feed the recipient suggestions on Send. They come from an
encrypted cache in this browser, refreshed when stale, on **Refresh contacts** and live while the popup is open (see *Contacts cache*).

Build: `./build.sh chrome` or `./build.sh firefox` creates `dist/<target>/` (Chrome: chrome://extensions, Developer mode, Load unpacked; Firefox: about:debugging, Load Temporary Add-on, pick manifest.json) and `dist/<target>.zip`.
Tests: `node --test tests/*.test.js` (no dependencies; Node 20+ for WebCrypto and ReadableStream).

## Sign in (OAuth 2.0 authorization code + PKCE, token tied to this browser)

Contract: `docs/superpowers/specs/2026-12-26-extension-oauth-design.md`. This is the only way the extension signs in: there is no
phone-approval flow and no pasted API token in the extension. Phone approval, Google, password and TOTP are all available on the
server's own sign-in page inside the sign-in window.

The popup's **Sign in** opens `src/signin.html` in a tab (popups close on blur). It asks for the **server** only: `sms.example.com` or
`https://sms.example.com` (the path and query are dropped, the host lowercased). It must be https: `http://` is refused, localhost and
private networks included. Then:

1. Host access is requested for that server only (`optional_host_permissions`, asked at run time).
2. `src/keystore.js` makes a **new** ECDSA P-256 key pair with WebCrypto, private key `extractable:false`, and keeps the `CryptoKey`
   objects in this extension's IndexedDB (`smsgw-extension` / `keys`, keyed by thumbprint). The private key cannot be read out, not
   even by the extension. Storage keeps only the thumbprint (`base64url(sha256(65-byte public point))`).
3. `identity.launchWebAuthFlow({url, interactive:true})` (`chrome.identity` / `browser.identity`, permission `identity`) opens
   `GET /oauth/authorize` with `client_id=smsgw-extension`, `redirect_uri = identity.getRedirectURL()`, a random `state`, the S256
   `code_challenge` of a 64-byte verifier and the `key_thumbprint`. You sign in and allow the extension. Closing the window, Deny, a
   wrong `state` or a server error end with a short message; what you typed stays in the field.
4. `POST /oauth/token` with the code, verifier, redirect URI and public key, signed with the new key (`X-Key-Timestamp`,
   `X-Key-Signature` over `POST|/oauth/token|sha256hex(body)|ts`). The answer must be `token_type: "key-bound"` with our thumbprint.
   `storage.local` then holds `{server, token, token_id, bound: true, thumbprint}`; a previous token is revoked (best effort, with its
   own key's proof) and its key deleted.

Every request carries `X-Key-Timestamp` (unix seconds) and `X-Key-Signature` (base64url raw `r||s`) over
`METHOD|<path>[?<query>]|sha256hex(body)|<ts>`; a config without a key binding makes no request at all. A copied token is useless
without this browser's key. Answers: `401 key_proof_skew` shows "Your computer's clock is off by more than 5 minutes" (the token is
kept); `401 key_proof_required` / `key_proof_invalid` (or the key is gone) drop the token and the key and offer sign-in with "This
browser's key no longer matches the token. Sign in again."; `403 extension_token_route_not_allowed` / `extension_token_origin` show
"This token cannot do that."; any other `401` ends the session ("Your session ended. Sign in again."). Extension tokens only reach the
server's allow-list (send text messages, read messages and conversations, read contacts and devices, `DELETE /api/v1/tokens/current`);
`tests/allowlist.test.js` checks that the extension calls nothing else.

Settings show "Signed in, tied to this browser (key XXXXXXXX)". **Sign out** revokes the token with its proof, then forgets the token,
its id and the key, but remembers the server: the next sign-in tab has it filled in, with the focus on **Sign in**. Keys left by an
abandoned sign-in are pruned when the sign-in tab opens. The token, verifier, code and signatures are never logged or shown.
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
