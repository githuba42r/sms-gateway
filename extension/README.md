# SMS Gateway browser extension (Chrome and Firefox, Manifest V3)

Toolbar popup: send a text, browse conversations, read a thread and reply, open the web app. Right-click a selected number for "Text this number".

Setup: in the web app create an API token with `send` and `read` scopes (API tokens page), then open the extension's settings, enter the server host and the token and press Save (the browser asks for access to that server only).

Build: `./build.sh chrome` or `./build.sh firefox` creates `dist/<target>/` (Chrome: chrome://extensions, Developer mode, Load unpacked; Firefox: about:debugging, Load Temporary Add-on, pick manifest.json) and `dist/<target>.zip`.

The token lives in the browser's extension storage on this machine. No server change was needed: requests use `Authorization: Bearer` with host permission, so no CORS or cookie is involved.

## Sign in with your phone

With no token stored, the popup offers **Sign in with your phone**. It opens `src/signin.html` in a tab (popups close on blur):
enter the server and your email or mobile number, then approve on the phone by tapping the number shown in the tab. The tab polls
`GET /api/v1/auth/phone/{id}/status` every 2 s (the poll secret goes in the `X-Login-Secret` header and lives in `storage.session`
only), then calls `complete`, which returns an API token (stored in `storage.local`). If the account needs an authenticator code, the
tab asks for it; "Lost your authenticator?" (shown when the server can send email) asks for a recovery link with the
challenge from that answer, through the same `POST /api/v1/auth/login/totp/email-recovery` as the web login. Plain http is only accepted for localhost and private networks (127.0.0.1, ::1, 10.x, 172.16-31.x, 192.168.x, `.local`), for the manual token path too; changing the server requires a token for the new server. **Sign out** (options) calls
`DELETE /api/v1/tokens/current` and clears the token. Entering an API token by hand in options still works.
Tests: `node --test tests` (`tests/contract.test.js` checks the requests and answer parsing against the shared contract in
`docs/test-vectors-phone-auth.json`).

Host access is requested at run time for your server only. Both manifests use `optional_host_permissions` (Firefox 128 or newer; `optional_permissions` for hosts is deprecated there and invalid in Chrome). `src/sanitize.js` is a copy of the web app's display sanitiser (a test keeps them identical).
