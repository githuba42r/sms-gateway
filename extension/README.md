# SMS Gateway browser extension (Chrome and Firefox, Manifest V3)

Toolbar popup: send a text, browse conversations, read a thread and reply, open the web app. Right-click a selected number for "Text this number".
Contact names load automatically when the popup opens (read-only, kept in memory only) for the messages list, the thread title and the
recipient suggestions on Send; there is no sync button.

Build: `./build.sh chrome` or `./build.sh firefox` creates `dist/<target>/` (Chrome: chrome://extensions, Developer mode, Load unpacked; Firefox: about:debugging, Load Temporary Add-on, pick manifest.json) and `dist/<target>.zip`.
Tests: `node --test tests` (no dependencies; Node 20+ for WebCrypto).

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
