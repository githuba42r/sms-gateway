# Phase 1 acceptance checks

Task 19 extends this file. Sections are appended per area.

## Web UI manual checks

The web UI was built and smoke-tested without a browser display: pages were fetched with curl (status, redirects, headers) and the
Flask test suite asserts CSP, no inline script/style and access control. Nothing below has been viewed by eye. Walk these in a real
browser (desktop and a phone-width window, light and dark OS theme) against a running server (`python -m smsgw`).

1. First run: `/` redirects to `/login`; `/login` offers a link to `/setup`; create the admin on `/setup`; you are sent to `/` signed in. `/setup` now 404s.
2. Sign out (top right) returns to `/login`; wrong password shows an error and no stack trace.
3. `/signup` (with SIGNUP_ENABLED=true): create an account; it says approval is required; it cannot sign in until approved on `/admin/accounts`. Approve and reject both work (Reject asks for confirmation).
4. As that normal user: nav shows no Accounts / Push (FCM) links; typing `/admin/fcm` gives a 403 error body.
5. `/admin/fcm`: instructions read correctly. Paste a bogus service-account JSON: error shown, status stays "Configured: no". Paste a real one: status becomes yes with the project id; the textarea is cleared; the private key and client email are never displayed. Save the four client options; reload and they are pre-filled.
6. `/devices/pair`: QR renders, one-time code shown, countdown ticks and, at zero, the QR clears and "Generate a new code" appears. Scan the QR with the Android app (client options are embedded when saved).
7. `/devices`: the paired device shows status badge (online / stale / unreachable / unregistered), last heartbeat, battery, network, app version. Rename (prompt), Make default device, Set default SIM, Probe and Resync (success / error messages), Unpair (confirm dialog).
8. `/`: device picker defaults to the account default device, SIM picker to its default SIM (or "Phone default"). Send to a real number: a pending line appears and moves queued -> sent -> delivered without reloading (5 s polling).
9. `/conversation/<number>`: send from the thread box; a pending bubble appears, then the real message after the phone syncs. Receive an SMS on the phone: it appears within about 5 s. Switch to another tab for a minute: network polling stops (browser dev tools, Network panel) and resumes on return.
10. Spoofing: have a message arrive containing U+202E / U+200B (or send yourself one); it must render with a visible `U+202E`-style marker, never reorder the text.
11. `/webhooks`: create with a real https URL; the signing secret appears once with a working Copy button and is gone after reload. Test button queues an event and the delivery table shows status / attempt / response. Disable, enable, delete (confirm).
12. `/tokens`: create a token (scopes, optional device restriction); secret shown once with Copy; the token works as `Authorization: Bearer` against `/api/v1/devices`; Revoke makes it fail with 401.
13. Browser console: no CSP violations or script errors on any page (open dev tools, load every page).
14. Firebase sign-in (only if configured): with IDENTITY_PROVIDER=firebase, `firebase_web_config` set in settings and the Firebase JS SDK compat files placed in `smsgw/web/static/vendor/firebase/`, `/login` shows "Sign in with Google" alongside the local form. Without all three it must show only the local form.
15. Layout: narrow (phone) window has no horizontal page scroll; dark mode is legible; tables scroll inside their card.

### Web UI known limitations (checked/accepted in phase 1)

- Late-sync cursor: the thread view polls with an `after` cursor of the newest message seen (ordered by `ts_ms`). A message that syncs from the phone later but carries an older `ts_ms` than the newest one already shown is not fetched until the page is reloaded. Check after an offline phone catches up: reload the thread and confirm nothing is missing.
- Pending bubbles: the message API does not expose the originating job id, so a sent message's pending bubble is replaced by the synced `out` message matched on identical body, direction and time (send time minus 2 minutes of clock slack). Two identical texts sent within 2 minutes are matched one-to-one. A job that fails stays visible, marked "NOT SENT" with the reason; a reload drops pending bubbles.
- Sanitiser Unicode tables: the Cf (format) code points are a pinned range list (`CF_RANGES` in `smsgw/web/sanitize.py`, identical regex in `static/sanitize.js`), not the runtime's tables (the venv Python reports Unicode 15.1 and is a subset of the list; Unicode 16.0 and node 20's 17.0 give exactly the list). A test fails if a newer Python reports a Cf code point not in the list; extend both twins and the vectors together.
- Additional manual checks: type a webhook URL, press Edit on it, change events/template/device/SIM scope and Save; secrets (webhook signing secret, API token) vanish from the page when "Done" is pressed; with the server stopped, an action shows "Network error" and does not redirect; with the session expired (clear the cookie), an action redirects to `/login`.

## Two-factor, admin CLI and Firebase guide (Task 20), manual checks

None of this has been viewed in a browser either. Walk it with a real authenticator app:
- `/account/security`: Set up an authenticator, scan the QR (or type the secret), enter a code, save the 10 recovery codes (shown once). Sign out; sign in again: password, then the code step; a wrong code stays on the step; a recovery code works once and the page tells you how many remain; after 5 failures (passwords and codes together) the account locks for 15 minutes.
- Same page: generate new recovery codes and turn two-factor off (both need password and a current code).
- First run (`/setup` on an empty database): after creating the administrator the page offers the security page and mentions `python -m smsgw admin reset-password <username>`.
- Admin CLI (server stopped or running, same environment as the server): `python -m smsgw admin list | reset-password <user> [--stdin] | disable-totp <user> | create <user> [--stdin]`. Exit 0 done, 1 refused, 2 usage. It never creates the master key. Limitation: resetting a password does not end already-issued browser sessions (cookie sessions are not revocable server side yet).
- `/admin/firebase-guide`: each link opens the right Google console (links and role names are from memory and may have moved). With push unconfigured an admin sees the banner on every page; Dismiss hides it until the browser session ends; after configuring on `/admin/fcm` it is gone. "Remove Firebase configuration" on `/admin/fcm` asks for confirmation, then sends return 503 `push_unavailable`.
