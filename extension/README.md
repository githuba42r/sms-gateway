# SMS Gateway browser extension (Chrome and Firefox, Manifest V3)

Toolbar popup: send a text, browse conversations, read a thread and reply, open the web app. Right-click a selected number for "Text this number".

Setup: in the web app create an API token with `send` and `read` scopes (API tokens page), then open the extension's settings, enter the server host and the token and press Save (the browser asks for access to that server only).

Build: `./build.sh chrome` or `./build.sh firefox` creates `dist/<target>/` (Chrome: chrome://extensions, Developer mode, Load unpacked; Firefox: about:debugging, Load Temporary Add-on, pick manifest.json) and `dist/<target>.zip`.

The token lives in the browser's extension storage on this machine. No server change was needed: requests use `Authorization: Bearer` with host permission, so no CORS or cookie is involved.
