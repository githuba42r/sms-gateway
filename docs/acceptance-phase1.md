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
5. `/admin/fcm` Push messaging settings (needs a browser; scroll the page down so the top flash is off screen). Follow the page literally as a first-time admin, starting with FCM unconfigured (the admin banner "Push notifications (Firebase) are not configured" links to `/admin/fcm#step-1`):
   1. Layout: Status card (Configured: no, "Not configured yet. Complete step 1 and step 2."), a "Which file is which?" table (2 columns), then exactly two numbered cards "Step 1" and "Step 2", then an "Advanced (usually skip)" card with three collapsed sections (permissions, API-key restrictions, "already enabled?" API check), then Remove Firebase configuration. `/admin/firebase-guide` carries no numbered step list, shows the same table, the troubleshooting table, Advanced notes, Google sign-in.
   2. Step 1 by hand. Firebase console, gear icon, Project settings, General tab, Your apps card, select the Android app (or Add app, Android, `com.a42r.smsgateway`, skip the wizard screens), press the *google-services.json* button. On the page choose that file under *Load from google-services.json* (or paste it and press the button): the four fields fill and "Filled projectId ... review and press Save" shows; nothing is saved yet. Press *Save client options*: inline "Client options saved", and the green line under Step 1 reads "Client options saved, project <id>". Reload: fields pre-filled, green line still shown.
   3. Wrong files in the Step 1 loader: a service-account JSON gives "service-account key (a secret), not google-services.json"; a random JSON "not a google-services.json"; invalid text "not valid JSON"; a file over 256 KB is refused; a google-services.json for another package gives "no client for package com.a42r.smsgateway".
   4. Wrong files in the Step 2 box (press *Validate and store*): google-services.json gives red "This is google-services.json (public client config), not a service-account key ..." plus a *Use it for Client options* button (pressing it fills the four fields and clears the box); an OAuth client-secret JSON (with an `installed` or `web` key) gives "This is an OAuth client secret file ..."; `{"hello":"world"}` lists the missing fields and what a key contains. In every case nothing is stored and the file content is not echoed. A bogus but well-formed key gives "Google rejected the key" (or, with the server's network disconnected, "timed out ... network access to Google" within about 15 s). While validating a spinner shows and the button is disabled.
   5. Step 2, Route A by hand. After step 1 is saved the links carry your project id (hover: `.../project/<id>/settings/serviceaccounts/adminsdk`). Firebase console, gear icon, Project settings, *Service accounts* tab, *Firebase Admin SDK* section, scroll below the code snippet to *Generate new private key*, *Generate key*; note that the "N service accounts" link on the right opens Google Cloud's list and is not the download.
   6. Step 2, Route B by hand (use if Route A has no usable button): Google Cloud console, IAM & Admin, Service Accounts (link has `?project=<id>`), click the account whose email starts `firebase-adminsdk-`, Keys tab, Add key, Create new key, JSON, Create. Also read the "if neither works" box (organisation policy `iam.disableServiceAccountKeyCreation`, or Owner / Service Account Key Admin).
   7. Upload (or paste) the downloaded key and press *Validate and store*: spinner, then green "Validated, Google accepted the key, project <id>" under Step 2; the paste box and chooser are replaced by a read-only summary "Service account stored (encrypted), project <id>" with *Re-initialise* and *Reset*; the key and client email are never shown. Status shows Configured: yes and the page says the whole setup is done once *Re-initialise* ends with a tick, and that pairing a phone comes later with the Android app. Reload: same configured view.
   8. *Re-initialise*: spinner, then "Validated: token obtained ..." with a tick (disconnect the server's network first to see the red timeout message).
   9. *Reset*: confirm, then choose whether to clear or keep client options; the page returns to the paste/upload box. Settings, Audit log shows `settings.fcm.update`, `settings.fcm.reinit`, `settings.fcm.delete` with no values.
   10. Advanced section: open "already enabled?": the link opens `https://console.cloud.google.com/apis/library/fcm.googleapis.com?project=<id>`; "API enabled" means nothing to do. With a project id containing odd characters (type `a;b` into projectId, do not save) the links stay generic.
   11. With `FCM_SERVICE_ACCOUNT` pointing at a file: read-only summary with *Re-initialise* working and *Reset* disabled with an explanation; Step 2 line says the key is loaded from the file.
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

Login security setup (Task 23 fix 1) and Google sign-in, literal browser walkthrough for the administrator. Needs a real Firebase
project for part D; parts A-C and F need nothing external. Use a throw-away data directory. Nothing here has been viewed in a
browser by the implementer.

A. Open **Settings, Authentication** (`/admin/auth`). The top line under "Login security setup" summarises the state. There are five step cards in order.
- [ ] Step 1 says local sign-in is on and cannot be turned off; it shows `admin reset-password`, `admin enable` and `admin disable-totp`. Run `... admin enable boss` (an active admin): "already active". Block the second administrator, then run `admin enable <name>` on the host: the account is active again and the Audit log has `user.enable` with `via=cli`. `admin enable <an ordinary user>` is refused.
- [ ] Step 2: follow it as a normal user (not the admin): *Security*, *Set up an authenticator*, scan, *Activate*, the 10 recovery codes appear once. Sign out and in: the code prompt appears. Tick "Use a recovery code instead" and use one. On Users the admin sees 2FA on/off only.
- [ ] Step 3: the green line states the policy you saved ("Signup is open; new accounts wait for your approval ..."). Untick signup, save: the line changes to "Signup is closed ...". Without SMTP it says you copy the one-time invitation link; create an invitation under Users and confirm that link is shown for you to copy.

B. Step 4a in the Firebase console (follow only what the page says; Google may rename buttons, the field names stay):
- [ ] Authentication, *Get started*, *Sign-in method*, Google, Enable, support email, Save.
- [ ] Gear icon, Project settings, General, *Your apps*, the Web icon `</>`, register; the `firebaseConfig` block shows `apiKey`, `authDomain`, `projectId`, `appId`.
- [ ] Authentication, Settings, *Authorized domains*, *Add domain*: the host shown in step 4 (the host of this server's PUBLIC_URL).

C. Step 4b on the page:
- [ ] Before saving, the three green-line slots read "You're done when ..." in grey. The console links open in a new tab and go to generic `/project/_/` pages.
- [ ] Paste the Project ID and the four values, press Save: "Web config saved - project <id>" turns green and the console links now point at your project.
- [ ] Tick *Enable Google sign-in*, Save: "Firebase authentication is on" turns green.
- [ ] Open `/login` in a private window: "Sign in with Google" is there and the third line reads "The login page now shows Sign in with Google". Untick, save: the button disappears and the line is grey again.
- [ ] Paste the Android `current_key` from google-services.json into `apiKey` instead (do not keep it): sign-in later fails with `auth/invalid-api-key` (this is the "which key" mistake). Restore the Web key.

D. Google popup (REAL BROWSER; reload `/login` each time):
- [ ] Press the button: the popup opens at once (the page fetched the config on load; there is no delay before the popup). Pick the Google account: you land signed in. Unknown users follow the signup policy ("waiting for administrator approval" / "signups are closed"); a blocked user gets "Sign in failed".
- [ ] Safari / strict popup blocker: the popup is allowed from your click. If blocked, the page says to allow popups for this site.
- [ ] Open the browser console on `/login`. KNOWN OPEN DECISION: Firebase's popup loads `https://apis.google.com/js/api.js`; the policy is strict (`script-src 'self'`), so if you see *Refused to load the script 'https://apis.google.com/js/api.js'* then Google popup sign-in is blocked. Record the result and tell the operator; nothing has been changed (see self-hosting.md, "Login-page security policy"). Local sign-in must work either way.

E. Failure modes (each shows the matching message):
- [ ] Open the server through a host name that is not in Authorized domains: the page says the address is not an authorised domain (`auth/unauthorized-domain`). Add it and retry.
- [ ] Disable the Google provider in Firebase: "The Google provider is not enabled" (`auth/operation-not-allowed`); enable it again.
- [ ] Block popups for the site: "The browser blocked the Google sign-in popup".
- [ ] Close the popup: "Google sign-in was cancelled".
- [ ] Set the Project ID to a different project than the Web app's: saving is refused (project mismatch).

F. Other pages and the rest of the setup checks:
- [ ] Other pages (`/signup`, `/account/security`, the admin pages) keep the strict policy (check the response header `Content-Security-Policy`: no `connect-src`/`frame-src`). With Google sign-in disabled, `/login` is strict too.
- [ ] Two administrators each press Block/Delete on the other at the same moment (two browsers): exactly one succeeds and the other is refused with `last_admin`/unauthorised; the audit log shows `*.denied` for refused attempts. An administrator pressing Reject on their own row via an old script (`POST /api/v1/admin/accounts/<own id>/reject`) gets `409 cannot_modify_self`.
- [ ] `server/tools/vendor_firebase.sh --check` prints OK (needs npm and network).
