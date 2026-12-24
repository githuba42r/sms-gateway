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
5. `/admin/fcm` (needs a browser; scroll the page down so the top flash is off screen):
   1. Paste a bogus service-account JSON and press *Validate and store*: directly under the buttons a spinner and "Validating with Google..." appear, the button is disabled, then a red message names the problem (not valid JSON / missing fields / Google rejected the key). The page stays unconfigured.
   2. Upload (or paste) the real downloaded JSON: after the spinner a green "Validated: token obtained for project <id> (stored encrypted)" shows; the paste box and file chooser disappear, replaced by a read-only box "Service account stored (encrypted) - project <id>, stored <time>" with *Re-initialise* and *Reset*. The key and client email are never shown. Reload: the same configured view appears.
   3. *Re-initialise*: spinner, then "Validated: token obtained ..." (disconnect the server's network first to see the red "timed out ... network access to Google" message within about 15 s).
   4. *Reset*: confirm, then choose whether to clear or keep client options; the page returns to paste/upload with a status message. Settings, Audit log shows `settings.fcm.update`, `settings.fcm.reinit`, `settings.fcm.delete` with no values.
   5. Save the four client options: inline "Client options saved" status under that form; reload and they are pre-filled.
   6. With `FCM_SERVICE_ACCOUNT` pointing at a file: read-only summary with *Re-initialise* working and *Reset* disabled with an explanation.
6. `/devices/pair`: QR renders, one-time code shown, countdown ticks and, at zero, the QR clears and "Generate a new code" appears. Scan the QR with the Android app (client options are embedded when saved).
7. `/devices`: the paired device shows status badge (online / stale / unreachable / unregistered), last heartbeat, battery, network, app version. Rename (prompt), Make default device, Set default SIM, Probe and Resync (success / error messages), Unpair (confirm dialog).
8. `/`: device picker defaults to the account default device, SIM picker to its default SIM (or "Phone default"). Send to a real number: a pending line appears and moves queued -> sent -> delivered without reloading (5 s polling).
9. `/conversation/<number>`: send from the thread box; a pending bubble appears, then the real message after the phone syncs. Receive an SMS on the phone: it appears within about 5 s. Switch to another tab for a minute: network polling stops (browser dev tools, Network panel) and resumes on return.
10. Spoofing: have a message arrive containing U+202E / U+200B (or send yourself one); it must render with a visible `U+202E`-style marker, never reorder the text.
11. `/webhooks`: create with a real https URL; the signing secret appears once with a working Copy button and is gone after reload. Test button queues an event and the delivery table shows status / attempt / response. Disable, enable, delete (confirm).
12. `/tokens`: create a token (scopes, optional device restriction); secret shown once with Copy; the token works as `Authorization: Bearer` against `/api/v1/devices`; Revoke makes it fail with 401.
13. Browser console: no CSP violations or script errors on any page (open dev tools, load every page).
14. Firebase sign-in: superseded by the Task 23 checks below (configured under Settings, Authentication).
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

## Email, invitations and email recovery (Task 21), manual checks

Real provider delivery has NOT been tested (only a local SMTP sink and the fake mailer), and none of the pages has been viewed in a browser.
- Configuration: env `SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_SECURITY=starttls|ssl|none`, or `/admin/email` (saved values override env as a whole; the password is stored encrypted and never shown again; "Remove saved settings" falls back to env). Use "Send test email" first. Mail is queued in an `outbox` table and sent by the scheduler (every 15 s; 3 attempts, back-off 1 min then 5 min), so a slow or dead SMTP server never blocks a request; the test button is the one synchronous send (10 s timeouts).
- Without SMTP: invitations show the link once on `/admin/users` (copy it), signup skips email verification (the signup page says so), email-based TOTP recovery and email change are unavailable (recovery codes, or an administrator via `/admin/users` "Disable two-factor" / CLI `admin disable-totp`).
- Signup (`SIGNUP_ENABLED=true`) asks for an email. With SMTP the account stays `unverified` until the emailed link (24 h) is used, then waits for approval if `SIGNUP_REQUIRES_APPROVAL`.
- Invitations (`/admin/users`): create, resend (earlier links die), revoke (removes the account while still invited). The link `/invite/<token>` lets the invitee set a password; with Google sign-in configured the page also offers "Continue with Google", which links the invited account only when Google's VERIFIED email equals the invited email. Opening a link page changes nothing (a mail scanner cannot burn it); the token is only used when the button is pressed.
- Known limitation: there is no "forgot password" flow. Resending an invitation only works for invitations that have not been accepted yet (an active account gets 409); to reset an active user's password use the CLI `admin reset-password`.
- Operations notes: the one-time tokens travel in URL paths (`/invite/<token>`, `/verify-email/<token>`, `/totp/recover/<token>`); configure reverse proxies / access logs NOT to log request paths for those prefixes. Token consumption is a single atomic UPDATE; on a database run at READ COMMITTED a concurrent `issue` and `consume` for the same (account, kind) can briefly both succeed in one order (the consumed token is the older one and was live when used), which is harmless but noted. Signup answers differ slightly in timing between a new and an already-used email.
- `email_verified` is only set when the address was proven: an emailed invitation link or a Google-verified identical email. An invite copied by the admin (no SMTP) leaves it unverified; verify later via the email card on `/account/security` (entering the same address re-sends a verification link). Stale never-used signups (status `unverified` or `rejected`, never active, no devices/jobs/messages/webhooks/tokens, older than 24 h) are displaced by a new signup/invite for the same address; a scheduler step hourly deletes such `unverified` accounts older than 48 h and clears the email of such `rejected` ones. Rejecting a pending account marks it `rejected`; "rejecting" (disabling) an account that was ever active marks it `disabled`: it cannot sign in, keeps its data and email, is never displaced or purged, and Approve re-enables it. Google linking needs a live (unexpired, not revoked) invitation.
- Outgoing SMTP credentials without TLS (`SMTP_SECURITY=none`) are refused for non-local hosts unless `SMTP_ALLOW_INSECURE_AUTH=true` (a warning is logged at start-up when configured); each outbox send has a 15 s wall-clock deadline.
- Lost authenticator: on the second login step press "Lost your authenticator?" then "Email me a recovery link" (needs a verified email on the account and SMTP). The link (30 min, once, tied to the current password) turns two-factor off and invalidates the recovery codes, signs you in and opens `/account/security?setup=1` where the new-authenticator screen is shown; skipping needs a second confirmation. Security notice emails go out for two-factor enabled/disabled/recovered, an accepted invitation, and an email change (old and new address).
- Email change (`/account/security`): needs the password (and a code when two-factor is on); the link goes to the new address and nothing changes until it is used.
- Unverified signups (with SMTP) show on `/admin/users` as `unverified`; the scheduler deletes never-used ones after 48 h. Disabling an active user locks their sessions, tokens, paired phones and webhooks at once (data is kept); approving them again restores access.

## Role separation, admin console, first-run gate and Google sign-in (Task 23), manual checks

Nothing here has been viewed in a browser by the implementer. Use a throw-away data directory (not your running dev server).

First run (empty database):
- [ ] `/login`, `/signup`, `/`, `/devices`, `/admin/users`, `/account/security`, an `/invite/...` link all redirect to `/setup`. There is no username/password form anywhere except `/setup` itself. `/healthz` and static files still load.
- [ ] Create the administrator on `/setup` (the optional two-factor offer still appears), then `/setup` is 404 and `/login` shows the normal form.

Admin experience (sign in as the administrator):
- [ ] You land on **Users**. The top navigation has exactly two entries, **Users** and **Settings** (plus Security and Sign out). No Messages, Devices, Webhooks, API tokens, pairing or compose anywhere. Typing `/`, `/devices`, `/devices/pair`, `/webhooks`, `/tokens` or `/conversation/x` redirects back to Users; `/admin` and `/admin/accounts` also land on Users.
- [ ] The strip on Users shows counts (local/cloud users, pending, blocked, devices online/stale/blocked, queued jobs) and three chips (Push, Google sign-in, Email) that link to the settings pages.
- [ ] Filter by type (Local / Cloud), by status (Pending approval, Invited, Blocked) and search by name or email. Approve and Reject a pending signup; Create/invite a user; resend and revoke an invitation.
- [ ] Open a user: devices are listed (name, status, last heartbeat, app version, battery, SIM count) with **no phone numbers**. Block a device: the phone's next heartbeat/pull is refused and its queued messages fail as `device_blocked`; Unblock restores it. Remove a device (type its name). Block a user: their browser session, API keys, phones and webhooks stop at once; Unblock restores them. Delete a user (type the name): everything of theirs is gone. You cannot block or delete yourself (no button, and the API refuses).
- [ ] Message text, webhook URLs and API-key values never appear on any admin page.
- [ ] Settings has tabs: Overview, Push messaging (FCM, links to the Firebase guide), Authentication, Email (SMTP), Audit log. Block/unblock/delete and each settings change appear in the Audit log with no secrets or setting values.
- [ ] Authentication: save a project id and Web config, tick Enable: the change is live without a restart (open `/login` in another browser). Untick: the Google button disappears. There is no way to turn off password sign-in. Signup policy changes apply at once. If the vendored SDK file is missing the page shows "Firebase JS SDK not vendored".

User experience (sign in as a normal user, a different account):
- [ ] Navigation is Messages, Devices, Webhooks, API tokens; no Users/Settings. `/admin/users` and `/admin/settings` show 403. Pair a phone, create an API key, add a webhook, send a message: all as before.
- [ ] An administrator who tries a user API call (e.g. `curl` an old token) gets `403 admin_cannot_use_user_features`.

Google sign-in on `/login` (CAN ONLY BE VERIFIED BY A HUMAN IN A REAL BROWSER with a real Firebase project):
- [ ] With Authentication enabled and configured, `/login` shows "Sign in with Google" under the form; the popup opens, you pick a Google account, and you land signed in. Unknown users follow the signup policy (pending approval / signup disabled messages); a blocked user gets "Sign in failed".
- [ ] Open the browser console on `/login`: there must be NO Content-Security-Policy violation. KNOWN RISK: Firebase's popup flow loads Google's `https://apis.google.com/js/api.js` helper. The brief fixes `script-src 'self'`, so if the console reports that script as blocked, sign-in will fail; the one-line remedy is to append `https://apis.google.com` to `script-src` for `/login` in `smsgw/api/web.py` (the `after_request` hook). Decide whether to accept that.
- [ ] Other pages (`/signup`, `/account/security`, the admin pages) keep the strict policy (check the response header `Content-Security-Policy`: no `connect-src`/`frame-src`). With Google sign-in disabled, `/login` is strict too.
