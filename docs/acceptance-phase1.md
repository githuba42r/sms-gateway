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
   1. Layout: Status card (Configured: no, "Not configured yet. Complete step 1 and step 2."), a "Which file is which?" table (2 columns), then exactly two numbered cards "Step 1" and "Step 2", then an "Advanced (usually skip)" card with three collapsed sections (permissions, API-key restrictions, "already enabled?" API check), and no Reset card at the bottom (each file has its own Reset, see 5.9 and Task 27 below). `/admin/firebase-guide` carries no numbered step list, shows the same table, the troubleshooting table, Advanced notes, Google sign-in.
   2. Step 1 by hand. Firebase console, gear icon, Project settings, General tab, Your apps card, select the Android app (or Add app, Android, `com.a42r.smsgateway`, skip the wizard screens), press the *google-services.json* button. On the page choose that file under *Load from google-services.json*: it loads at once (no button press needed; the paste box empties). Pressing *Load from google-services.json* afterwards with the paste box empty simply re-reads the chosen file and shows the same green message, never a red "choose a file or paste first". Alternatively paste the contents and press the button. Either way the four fields fill and "Filled projectId ... review and press Save" shows; nothing is saved yet. Press *Save client options*: inline "Client options saved", and the green line under Step 1 reads "Client options saved, project <id>". Reload: the loader and inputs are gone and the four values show as a read-only list (apiKey in full) with *Reset client options*; the green line still shows. To change a value press *Reset client options*, confirm, add the file again.
   3. Wrong files in the Step 1 loader: a service-account JSON gives "service-account key (a secret), not google-services.json"; a random JSON "not a google-services.json"; invalid text "not valid JSON"; a file over 256 KB is refused; a google-services.json for another package gives "no client for package com.a42r.smsgateway".
   4. Wrong files in the Step 2 box (press *Validate and store*): google-services.json gives red "This is google-services.json (public client config), not a service-account key ..." plus a *Use it for Client options* button (pressing it fills the four fields and clears the box); an OAuth client-secret JSON (with an `installed` or `web` key) gives "This is an OAuth client secret file ..."; `{"hello":"world"}` lists the missing fields and what a key contains. In every case nothing is stored and the file content is not echoed. A bogus but well-formed key gives "Google rejected the key" (or, with the server's network disconnected, "timed out ... network access to Google" within about 15 s). While validating a spinner shows and the button is disabled.
   5. Step 2, Route A by hand. After step 1 is saved the links carry your project id (hover: `.../project/<id>/settings/serviceaccounts/adminsdk`). Firebase console, gear icon, Project settings, *Service accounts* tab, *Firebase Admin SDK* section, scroll below the code snippet to *Generate new private key*, *Generate key*; note that the "N service accounts" link on the right opens Google Cloud's list and is not the download.
   6. Step 2, Route B by hand (use if Route A has no usable button): Google Cloud console, IAM & Admin, Service Accounts (link has `?project=<id>`), click the account whose email starts `firebase-adminsdk-`, Keys tab, Add key, Create new key, JSON, Create. Also read the "if neither works" box (organisation policy `iam.disableServiceAccountKeyCreation`, or Owner / Service Account Key Admin).
   7. Upload (or paste) the downloaded key and press *Validate and store*: spinner, then green "Validated, Google accepted the key, project <id>" under Step 2; the paste box and chooser are replaced by a read-only summary "Service account stored (encrypted), project <id>" with *Re-initialise* and *Reset service-account key*; the key and client email are never shown. Status shows Configured: yes and the page says the whole setup is done once *Re-initialise* ends with a tick, and that pairing a phone comes later with the Android app. Reload: same configured view.
   8. *Re-initialise*: spinner, then "Validated: token obtained ..." with a tick (disconnect the server's network first to see the red timeout message).
   9. *Reset service-account key* and *Reset client options*: see the Task 27 walkthrough below (in-page confirmation per file; the old radio choice and bottom card are gone). Settings, Audit log shows `settings.fcm.update`, `settings.fcm.reinit`, `settings.fcm.reset`, `settings.fcm.client_options.reset` with no values.
   10. Advanced section: open "already enabled?": the link opens `https://console.cloud.google.com/apis/library/fcm.googleapis.com?project=<id>`; "API enabled" means nothing to do. With a project id containing odd characters (type `a;b` into projectId, do not save) the links stay generic.
   11. With `FCM_SERVICE_ACCOUNT` pointing at a file: read-only summary (no upload box) with *Re-initialise* working and *Reset service-account key* disabled with an explanation; Step 2 line says the key is loaded from the file. To change that key you edit the file and restart (docs/self-hosting.md). While the file is the source, `PUT {"service_account": ...}` and *Reset* answer `409 file_sourced` (nothing changes, no audit entry). A key stored through the UI/API before the file was configured would still win; reset it first.
   12. Step 1 values survive Step 2: with fewer than four client options saved (fresh page), type a change into a Step 1 field without saving, then validate or re-initialise a key: your typed value is still there. Once all four are saved Step 1 is a read-only list (nothing to type); *Reset client options* (confirm) brings the loader and empty inputs back.
   13. Failed *Re-initialise* (disconnect the server's network, press it): the red inline error appears AND the Step 2 line turns red ("Google did not accept the stored key at <time> ..."); reload: the red line is still there (the server remembers the last check until a new key is stored, a reinit succeeds, Reset, or a restart). A successful *Re-initialise* turns it green again.
   14. Project mismatch: save client options with a `projectId` that differs from the service account's `project_id`: a red inline warning under Step 1 names both ids; nothing is blocked. If only one id is well formed, the Step 2 console links still use that one.
   15. Submitting a key or client options more than 10 times in a minute is answered with 429.
   16. Stored but unusable key (Task 29): stop the server, start it with a different master key (or damage `fcm_service_account` in the database copy) and open `/admin/fcm`: Status says "no (stored key cannot be used)", the page shows a red message "the stored service account could not be decrypted ... press Reset service-account key on this page first", NO paste/upload box, and *Re-initialise* and *Reset service-account key* are offered. Reset (tick, confirm): focus moves to the status line, the message "Service-account key removed" appears and the upload box returns. Opening the second Reset panel closes the first.
6. `/devices/pair`: QR renders, one-time code shown, countdown ticks and, at zero, the QR clears and "Generate a new code" appears. Scan the QR with the Android app (client options are embedded when saved).
7. `/devices`: the paired device shows status badge (online / stale / unreachable / unregistered), last heartbeat, battery, network, app version. Rename (prompt), Make default device, Set default SIM, Probe and Resync (success / error messages), Unpair (confirm dialog).
8. `/`: device picker defaults to the account default device, SIM picker to its default SIM (or "Phone default"). Send to a real number: a pending line appears and moves queued -> sent -> delivered without reloading (5 s polling).
9. **Conversations** (`/conversations`, nav after Messages): a list on the left (newest first, contact names when contacts are synced) and the selected thread on the right (at 700 px or narrower: list first, then the thread with a back arrow). Choosing a conversation changes the address to `/conversation/<number>`, which also opens the page with that thread selected. Messages sit in day groups (Today, Yesterday, weekday and date), each with its time (hover for the full date and time); the arrow above the thread loads earlier messages. Send from the thread box; a pending bubble appears, then the real message after the phone syncs. Receive an SMS on the phone: it appears within about 5 s. Switch to another tab for a minute: network polling stops (browser dev tools, Network panel) and resumes on return.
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
- `/admin/firebase-guide`: each link opens the right Google console (links and role names are from memory and may have moved). With push unconfigured an admin sees the banner on every page; Dismiss hides it until the browser session ends; after configuring on `/admin/fcm` it is gone. *Reset service-account key* on `/admin/fcm` (in-page confirmation, tick *I understand*, red *Yes, reset ...* button) removes the stored key; afterwards sends return 503 `push_unavailable`.

## Email, invitations and email recovery (Task 21), manual checks

Real provider delivery has NOT been tested (only a local SMTP sink and the fake mailer), and none of the pages has been viewed in a browser.
- Configuration: env `SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_SECURITY=starttls|ssl|none`, or `/admin/email` (saved values override env as a whole; the password is stored encrypted and never shown again; "Remove saved settings" falls back to env). Use "Send test email" first. Mail is queued in an `outbox` table and sent by the scheduler (every 15 s; 3 attempts, back-off 1 min then 5 min), so a slow or dead SMTP server never blocks a request; the test button is the one synchronous send (10 s timeouts).
- Without SMTP: invitations show the link once on `/admin/users` (copy it), signup skips email verification (the signup page says so), email-based TOTP recovery and email change are unavailable (recovery codes, or an administrator via `/admin/users` "Disable two-factor" / CLI `admin disable-totp`).
- Signup (`SIGNUP_ENABLED=true`) asks for an email. With SMTP the account stays `unverified` until the emailed link (24 h) is used, then waits for approval if `SIGNUP_REQUIRES_APPROVAL`.
- Invitations (`/admin/users`): create, resend (earlier links die), revoke (removes the account while still invited). The link `/invite/<token>` lets the invitee set a password; with Google sign-in configured the page also offers the **Google** button (see "Invitation claimed with a different Google account" below); a Google account whose VERIFIED email equals the invited email still links directly from the login page. Opening a link page changes nothing (a mail scanner cannot burn it); the token is only used when the button is pressed.
- Known limitation: there is no "forgot password" flow. Resending an invitation only works for invitations that have not been accepted yet (an active account gets 409); to reset an active user's password use the CLI `admin reset-password`.
- Operations notes: the one-time tokens travel in URL paths (`/invite/<token>`, `/verify-email/<token>`, `/totp/recover/<token>`); configure reverse proxies / access logs NOT to log request paths for those prefixes. Token consumption is a single atomic UPDATE; on a database run at READ COMMITTED a concurrent `issue` and `consume` for the same (account, kind) can briefly both succeed in one order (the consumed token is the older one and was live when used), which is harmless but noted. Signup answers differ slightly in timing between a new and an already-used email.
- `email_verified` is only set when the address was proven: an emailed invitation link or a Google-verified identical email. An invite copied by the admin (no SMTP) leaves it unverified; verify later via the email card on `/account/security` (entering the same address re-sends a verification link). Stale never-used signups (status `unverified` or `rejected`, never active, no devices/jobs/messages/webhooks/tokens, older than 24 h) are displaced by a new signup/invite for the same address; a scheduler step hourly deletes such `unverified` accounts older than 48 h and clears the email of such `rejected` ones. Rejecting a pending account marks it `rejected`; "rejecting" (disabling) an account that was ever active marks it `disabled`: it cannot sign in, keeps its data and email, is never displaced or purged, and Approve re-enables it. Google linking (by claim or by equal verified email) needs a live (unexpired, not revoked, not replaced) invitation.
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
- [ ] You land on **Users**. The top navigation has exactly two entries, **Users** and **Settings** (plus Security and Sign out). No Messages, Devices, Webhooks, API tokens, pairing or compose anywhere. Typing `/`, `/devices`, `/devices/pair`, `/webhooks`, `/tokens`, `/conversations` or `/conversation/x` redirects back to Users; `/admin` and `/admin/accounts` also land on Users.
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
- [ ] Step 3: the green line states the policy you saved ("Signup is open; new accounts wait for your approval ..."). Choose "Invite only", save: the line changes to "Signup is invite only ...". Without SMTP it says you copy the one-time invitation link; create an invitation under Users and confirm that link is shown for you to copy.

B. Step 4a in the Firebase console (follow only what the page says; Google may rename buttons, the field names stay):
- [ ] Authentication, *Get started*, *Sign-in method*, Google, Enable, support email, Save.
- [ ] Gear icon, Project settings, General, *Your apps*, the Web icon `</>`, register; the `firebaseConfig` block shows `apiKey`, `authDomain`, `projectId`, `appId`.
- [ ] Authentication, Settings, *Authorized domains*, *Add domain*: the host shown in step 4 (the host of this server's PUBLIC_URL).

C. Step 4b on the page:
- [ ] Before saving, the three green-line slots read "You're done when ..." in grey. The console links open in a new tab and go to generic `/project/_/` pages.
- [ ] Paste the Project ID and the four values, press Save: "Web config saved - project <id>" turns green and the console links now point at your project.
- [ ] Tick *Enable Google sign-in*, Save: "Firebase authentication is on" turns green.
- [ ] Open `/login` in a private window: "Sign in with Google" is there and the third line reads "The login page now shows Sign in with Google". Untick, save: the button disappears and the line is grey again.
- [ ] Paste the Android `current_key` from google-services.json into `apiKey` instead (do not keep it): sign-in later fails. The code depends on the key: a wrong or restricted key gives `auth/api-key-not-valid.please-pass-a-valid-api-key.` and the page says "Google rejected the Firebase Web API key ... wrong, or restricted"; an unrestricted Android key of the same project probably works for web sign-in anyway (record what you see); `auth/invalid-api-key` appears only for an empty key or one containing `:` ("empty or malformed"). Restore the Web key.

D. Google popup (REAL BROWSER; reload `/login` each time):
- [ ] Press the button: the popup opens at once (the page fetched the config on load; there is no delay before the popup). Pick the Google account: you land signed in. Unknown users follow the signup policy ("waiting for administrator approval" / "signups are closed"); a blocked user gets "Sign in failed".
- [ ] Safari / strict popup blocker: the popup is allowed from your click. If blocked, the page says to allow popups for this site.
- [ ] With Google sign-in on, merely loading `/login` (no click) contacts Google (Network tab: the `authDomain` helper frame and the Google script attempt) and, with no proxy override, logs one CSP error per load; the Authentication page step 5 and docs/self-hosting.md both say so. With Google sign-in off, `/login` makes no request to Google.
- [ ] Open the browser console on `/login` with Google sign-in on and NO proxy override: the console shows *Refused to load the script 'https://apis.google.com/js/api.js'* on every load, the button does not open the popup, and local login still works. This is expected: nothing in the app loosens the policy. Pick one of the three alternatives in step 5 of the Authentication page (Alternative 1 local only, 2 reverse-proxy override, 3 localhost test) and continue below.
- [ ] Alternative 2 (or 3): with the nginx or Caddy snippet from step 5 in place, `curl -sI https://<host>/login | grep -i content-security` prints exactly ONE line containing `script-src 'self' https://apis.google.com`; `/signup` prints the strict policy. The popup now opens (Safari included). Then, as a negative check, change the proxy to ADD a second header instead of replacing: two lines show and the console error returns (the troubleshooting row "two Content-Security-Policy headers"). Restore the replacement.
- [ ] Alternative 3: run the one-line `docker run ... caddy reverse-proxy` from step 5, open `http://localhost:8081/login`: the popup opens; `localhost` needed no change in Authorized domains. Opening the same page through a host name missing from Authorized domains opens the popup but ends with `auth/unauthorized-domain`.
- [ ] The three alternatives, the picker table and the policy strings in step 5 match docs/self-hosting.md. Repeatable proxy check without a browser: `SMSGW_PROXY_DOCKER=1 .venv/bin/pytest tests/web/test_csp_proxy_docker.py` (needs docker; runs the documented snippets against a live app).

E. Reverse-proxy tabs and Copy links (Task 28; REAL BROWSER, `/admin/auth`, step 5, alternative 2):
- [ ] Open `/admin/auth#alt-proxy`: a tab bar with **nginx**, **Caddy**, **Local test proxy**, **Header-only reference**; nginx is selected and its panel (the complete nginx config, starting with the "WHAT TO CHANGE" checklist and containing `proxy_pass http://127.0.0.1:8080;`) is visible; the other three panels are not. Click each tab: the selected tab is underlined/bold, its panel replaces the previous one, and the address bar changes to `#alt-proxy-nginx`, `#alt-proxy-caddy`, `#alt-proxy-local`, `#alt-proxy-header`. Browser Back does not step through the tabs (no history entry per tab).
- [ ] Reload with `/admin/auth#alt-proxy-caddy`, then `#alt-proxy-local`, `#alt-proxy-header`: that tab is selected and scrolled into view. `#alt-proxy-nonsense` shows the first tab. Pick Local, then click the *Alternative 2* link in the picker table: the section opens on Local again (last used).
- [ ] Keyboard: Tab key to the tab bar (only the selected tab is a tab stop, with a visible focus ring); ArrowRight / ArrowLeft move and select (wrapping from the last to the first and back), `Home` selects the first, `End` the last; focus moves with the selection; Tab then moves into the panel.
- [ ] JavaScript disabled (browser settings or an extension): the same page shows no tab bar and no Copy links; all four panels are listed one under the other, each under its own heading, the configs are fully visible and selectable, and a hint under each heading says to select the text and press Ctrl+C.
- [ ] nginx on an older distribution (Debian 12 ships 1.22, Ubuntu 24.04 ships 1.24): save the full nginx config, run `nginx -t`: `syntax is ok` (the config uses `listen 443 ssl http2;`; on nginx 1.25.1 or newer expect only a deprecation warning for it). The comment lines in both configs wrap inside the code block at 1280 px (the WHAT TO CHANGE checklist is not cut off).
- [ ] Copy links: every example block (strict policy, current `/login` policy, replacement policy, each tab's config, the check commands, the localhost command) has a **Copy ...** link directly above it (for example **Copy nginx config**). Click **Copy nginx config**, a green "Copied nginx config" appears and disappears after a few seconds; paste into an editor and compare with the block: identical, including `sms.example.com`, the `CHANGE` markers and the `<authDomain>` placeholder (or your saved domain). Repeat for **Copy Caddyfile**, **Copy local test command** and, on the Header-only tab, **Copy current /login policy** and **Copy replacement policy**. Activate a Copy link with the Enter key too.
- [ ] Fallback: open the page over plain HTTP from a non-localhost address (no Clipboard API): the copy still works through the selection fallback, or, if the browser refuses, the text is selected and the message reads "Press Ctrl+C / Cmd+C to copy".
- [ ] Dark mode: tabs, focus ring and the Copy links are readable in both colour schemes.
- [ ] Deploy check: put the nginx config (hostnames/certificates changed) in place, `nginx -t`, reload; `curl -skI https://<host>/login | grep -ci '^content-security-policy'` prints 1, `/signup` prints the strict policy, and `grep -c '/invite/' /var/log/nginx/<host>.access.log` stays 0 after opening an invitation link. Repeatable without a browser: `SMSGW_PROXY_DOCKER=1 .venv/bin/pytest tests/web/test_csp_proxy_docker.py`.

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

## Setup status, view + Reset of the Firebase files, Authentication page fix (Task 27), manual checks

Needs a real browser, light AND dark colour scheme (browser dev tools, Rendering, emulate `prefers-color-scheme`). Start with a
fresh data dir: no Firebase, no SMTP, Google sign-in off.

A. Settings overview, from nothing to complete (`/admin/settings`):
- [ ] Top line: "2 of 4 required setup steps still to do" (push and email; the administrator account and local sign-in are already complete). Cards: *Administrator account* GREEN border, tick, "Complete"; *Push messaging (FCM)* RED border, cross, "Needs setup", detail names both missing parts and says sending returns 503; *Email (SMTP)* RED, cross, "Needs setup", detail starts "Required: needed to email invitations ..."; *Authentication (Google sign-in)* BLUE border, diamond, "Optional"; *Local sign-in* GREEN, tick, "Complete" (informational, always on). The Audit log card is plain (no status). Each card has a Set up / Open link to its page.
- [ ] Never colour only: hover or screen-reader the icon: its name is "Complete", "Needs setup" or "Optional"; the three shapes (tick, cross, diamond) differ and so do the words. Both colour schemes: borders, icons and labels stay legible (tokens `--setup-ok/--setup-bad/--setup-opt`, AA contrast on the card).
- [ ] The settings tabs show the same small icon after *Push messaging (FCM)*, *Authentication* and *Email (SMTP)*; the Users page chips (Push, Google sign-in, Email) show the icon and the same word (Needs setup / Optional / Complete).
- [ ] Complete push step by step (see the `/admin/fcm` checks below) and reload the overview after each: with only the service-account key stored it stays red and says client options are missing; with only the four client options it stays red and says the key is missing; with both it turns GREEN, "Complete". The summary line drops to "1 of 4".
- [ ] Complete Email on `/admin/email` (host, from, Save): the card turns green. Press *Remove saved settings* with no `SMTP_*` environment: red again. The page text reads "Required - needed to email invitations, verification links and two-factor recovery. Without it an admin must copy invitation links by hand (stopgap) and email recovery is unavailable." and the copy-link fallback on Users still works.
- [ ] Complete Authentication (save project id and Web config, tick *Enable Google sign-in*): the blue card turns GREEN, tick, "Complete (optional)".

B. `/admin/fcm`, view + Reset with confirm:
- [ ] Not configured: Step 1 shows the loader (choose file / paste, *Load from google-services.json*) and the four inputs; Step 2 shows the routes and the paste box/upload. No Reset button is visible.
- [ ] Save client options (choose the file, check, *Save client options*): the loader and the inputs DISAPPEAR and a read-only list shows projectId, applicationId, gcmSenderId and apiKey in full, plus the help text "To change one: press *Reset client options* ... then add google-services.json again", and a red-outlined *Reset client options...* button. Reload: same view.
- [ ] Store the service-account key: the paste box and the upload control DISAPPEAR; only the masked summary, *Re-initialise* and *Reset service-account key...* remain (the key and client email are never shown).
- [ ] Press *Reset service-account key...*: a red-bordered panel opens and keyboard focus moves into it. It says "This will delete: the stored service-account key ..." and "Sending messages will return 503 and phones can't be woken until you set this up again." The red *Yes, reset the service-account key* button is DISABLED. Tick *I understand*: it becomes enabled; untick: disabled again.
- [ ] *Cancel* closes the panel, nothing is deleted (reload: still configured); reopen: the tick is cleared. Open it again and press Escape: closes, focus returns to the Reset button, nothing deleted.
- [ ] Tick, press *Yes, reset the service-account key*: inline spinner then "Service-account key removed ..."; Step 2 returns to the paste box; the client options view is unchanged. Settings overview: push is red again. Audit log: `settings.fcm.reset`.
- [ ] Same for *Reset client options...*: the panel lists projectId, applicationId, gcmSenderId and apiKey (and says the key is kept); after confirming, the loader and empty inputs come back. Audit log: `settings.fcm.client_options.reset`.
- [ ] No browser confirm()/alert dialog appears anywhere in this flow.
- [ ] With `FCM_SERVICE_ACCOUNT` pointing at a file: *Reset service-account key* is disabled with the explanation (edit the file and restart); client options still have their own Reset.

C. Server-side enforcement (any shell with an admin session cookie and CSRF token, or the browser dev-tools console; replace values):
- [ ] With a key stored, re-submit one (`PUT /api/v1/admin/fcm` with `service_account`): `409 {"error":"already_configured","detail":"service account is already saved. Reset it first ..."}`. With all four options saved, `PUT` `client_options`: `409 already_configured`. The page itself never offers this; the browser shows the same sentence if two admin tabs are open and one adds the file after the other.
- [ ] `DELETE /api/v1/admin/fcm` and `DELETE /api/v1/admin/fcm/client-options` with no body: `422 confirmation_required`, nothing deleted. With `{"confirm":"reset"}` (or `?confirm=reset`): `200`.

D. Authentication page (`/admin/auth`) with push NOT configured (the red push banner is shown at the top of the page):
- [ ] Step 4's third line can reach "Google sign-in: ready" and the page never says "Firebase script bundle is not vendored" (the bundle is vendored). To see the real message, move `static/vendor/firebase/firebase-auth.bundle.js` away on a TEMP copy of the server: the page then shows the "Firebase JS SDK not vendored" note (`id="sdk-missing"`) and the third line mentions `vendor_firebase.sh`.
- [ ] `server/tools/vendor_firebase.sh --check` prints `firebase.LICENSE: matches a rebuild` and `VERSION: matches a rebuild` besides the SHA lines (needs npm and network).

## Setup wizards (Task 30), manual checks

Literal browser walkthrough of the three wizard pages (`/admin/auth`, `/admin/fcm`, `/admin/email`). Use desktop (1280 x 800) first, then a 375 px wide window, light and dark OS theme. The guide (`/admin/firebase-guide`) is NOT a wizard: it starts with an "On this page" list that jumps to each section.

A. The shared behaviour (do it on `/admin/auth`):
- [ ] A numbered stepper runs along the top: 1 Local sign-in, 2 Two-factor, 3 Signup policy, 4 Google sign-in, 5 Login-page policy. Steps 1 to 3 show a green tick, steps 4 and 5 a blue diamond (optional). The current step has a filled number and an underline; only that step's content is shown below it, under a heading "Step N of 5".
- [ ] A fresh server with Push and Email not configured: on `/admin/fcm` the steps show red crosses (required, still to do) and the page opens on the first step that is not complete; once all three are done it opens on step 1.
- [ ] *Next* and *Back* below the step move one step; *Back* is disabled on step 1 and *Next* on the last step. Focus lands on the step heading (press Tab: the next stop is inside the step, not the page top). The address bar becomes `#step-2`, `#step-3`, ... (no new history entry: the browser Back button leaves the page).
- [ ] Click any step in the stepper, including 5 straight away: nothing is locked. With the keyboard: Tab to the stepper, press Right/Left to move step by step, End/Home to jump to the last/first; focus stays on the stepper.
- [ ] Each step shows one sentence on what it is for and its "You're done when ..." line; the long explanations are behind a closed *More detail* box. No step needs scrolling past a wall of text for its instructions (code blocks are the exception).
- [ ] Open `/admin/auth#step-4` in a new tab: step 4 is shown. Open `/admin/auth#alt-proxy-nginx`: step 5 opens, alternative 2 is shown with the nginx tab selected and the page scrolled to it; the same for `#alt-proxy-caddy`, `#alt-proxy-local`, `#alt-proxy-header`, `#alt-proxy`, `#alt-local`, `#alt-localhost` (the matching alternative opens).
- [ ] Reload after choosing a step: the address (`#step-N`) brings you back to it. Nothing is stored in the browser (no localStorage entry).
- [ ] With JavaScript switched off (dev tools, Disable JavaScript): every step is listed one after the other under its own heading, the stepper is a plain list of links to them, no Back/Next buttons and no narrow-screen selector show, and every Copy hint says to select the text and press Ctrl+C.
- [ ] Reduced motion (OS setting or dev tools "prefers-reduced-motion: reduce"): no fade when the step changes.
- [ ] 375 px wide: the stepper is replaced by "Step N of 5" with a drop-down listing the steps and their status; picking an entry changes the step; Back/Next fill the width; no horizontal page scroll (the config blocks scroll inside their box).

B. `/admin/auth` step by step:
- [ ] Step 1 (Local sign-in and resetting an administrator password): the two CLI commands (`admin reset-password`, `admin enable`) are visible; *More detail* holds the lock-out and first-administrator notes.
- [ ] Step 2 (Two-factor): three numbered actions; *More detail* explains a lost authenticator and `admin disable-totp`.
- [ ] Step 3 (Signup policy): the two checkboxes and *Save policy* work and the done line states the policy.
- [ ] Step 4 (Google sign-in): the four console links, the five fields, the Enable box, the three done lines.
- [ ] Step 5 (Login-page policy): the picker table is first; alternative 1 is shown with its strict-policy block. Click the Alternative 2 link: that alternative replaces it and shows, in this order, a two-line recommendation, the nginx/Caddy/Local/Header tabs (arrow keys move between tabs) and the check commands; the current and replacement policy blocks are on the Header-only tab and the maintenance note (authDomain hard-coded; stays loosened after Google sign-in is off) is under *More detail*. At 1280x800 the non-code content of step 5 with Alternative 2 is about 730 px (code blocks excluded). Open `/admin/auth#alt-proxy-nginx` in a fresh tab: the stepper, the step heading and the tab bar are all on screen (the page does not jump to the panel below the tab bar). Press Next with the keyboard (Enter on the Next button): a 3 px blue ring surrounds the step heading; clicking Next with the mouse shows no ring. Tab through the proxy tabs: the tab bar is one stop, then the Copy link, then the code block (the panel itself is not an extra stop). The *Current state* line is above the stepper. Every block has its Copy link: press *Copy nginx config*, paste into an editor: identical to the block. Click Alternative 3: the one-line `docker run` with its Copy link.

C. `/admin/fcm`:
- [ ] Step 1 (Client options): condensed instructions, the file chooser/paste box, the four fields; after saving, the saved values appear read-only with *Reset client options*; the stepper icon for step 1 turns green.
- [ ] Step 2 (Service-account key): one-paragraph route A; *More detail* holds route B and the organisation-policy note; paste/upload and *Validate and store*; afterwards the read-only summary and *Reset service-account key*; with a stored key that cannot be used (see section 5.16 above) the red error and the Reset button show here.
- [ ] Step 3 (Verify): Configured / Project ID / source, *Re-initialise* (its own status line beside it), the done line, the note that pairing a phone and the Probe button come later, and the Advanced notes under *More detail*. After a successful *Re-initialise* all three stepper icons are green. **Restart the server** (a stored, valid key; the in-memory last check is gone): reload `/admin/fcm`: it opens on Step 1 (not Step 3), all three icons are green, and Step 3 reads "Setup complete ... Press Re-initialise to re-check" (after a *Re-initialise* it says "Last checked ..."). A failed *Re-initialise* turns Step 2 and Step 3 red with Google's error.
- [ ] The Settings hub card for Push links to `/admin/fcm#step-1`, `#step-2` or `#step-3` depending on what is missing; the Authentication card to `/admin/auth#step-4`; the Local sign-in card to `/admin/auth#step-1`.

D. `/admin/email` (two steps: 1 SMTP server, 2 Send a test email):
- [ ] Step 1 starts with "Required - needed to email invitations, verification links and two-factor recovery ..." and holds the form; the stepper icon is a red cross until SMTP is configured, then a green tick. Step 2 sends a test message.

## Invitation claimed with a different Google account (Task 32), literal two-browser walkthrough

Needs Google sign-in working end to end (Authentication page step 4 done, the proxy override of step 5 in place), signup CLOSED, SMTP optional.
Browser A = the administrator. Browser B = a second browser or a private window (no cookies from A).

- [ ] Browser A, Users: create an invitation for `ivy` with an email that is NOT the address of the Google account you will use (for example `ivy@example.com`). Copy the link (no SMTP) or take it from the email.
- [ ] Browser B: open the link. The page shows the password form AND a **Google** button with the line "You can use ANY Google account". Page source shows no Firebase script and no inline script (the Content-Security-Policy stays the strict one).
- [ ] Press **Google**: the browser goes to `/login`. A banner reads "Accepting the invitation for i***@example.com — sign in with any Google account to finish." with a **Cancel** button. The cookie `__Host-smsgw_invite_claim` exists (`smsgw_invite_claim` on a plain-http site; the `__Host-` prefix means the browser only accepts it as Secure, Path=/ and with no Domain, so sibling sites cannot plant it; HttpOnly, SameSite=Lax, 10 minutes) and does not contain the link.
- [ ] Press **Sign in with Google** and choose a Google account whose address differs from `ivy@example.com`: you land signed in as `ivy`. Browser A, Users: `ivy` is listed as a Google (cloud) user and still shows the invited email; the invited address receives "Your invitation was accepted with a Google account" naming the MASKED Google address only; Audit shows `user.invite.accept via=google_claim` with the masked address and no link.
- [ ] Browser B, open the same link again: "invalid, was already used or has expired". The claim cookie is gone.
- [ ] Expired or resent link: Browser A, create another invitation, open its link in B and press **Google** (banner appears), then in A press **Resend** for that user and in B choose a Google account: the error "This invitation is no longer valid" shows, nothing is linked and the old banner is gone on the next `/login` load. The NEW link works.
- [ ] Cancel: open a fresh link, press **Google**, on `/login` press **Cancel**: the banner disappears; Sign in with Google with an uninvited account now gives the closed-signup message below; the invitation link still works.
- [ ] Closed-signup message for an uninvited Google user: Browser B (no claim), on `/login` press the **Google** button (accessible name "Sign in with Google") and choose a Google account that has no invitation: "You signed in as g***@gmail.com. Signups are closed and this Google account has no invitation. Open your invitation link and press the Google button, or ask an admin to invite this address." (the masked address is that Google account's own).
- [ ] Unverified Google email: if you have a Google account with an unverified email (rare), the claim shows "Google has not verified the email address ..." and the invitation stays usable.
- [ ] Accepted risk (read it, do not test it): until it is used, anyone holding the link can claim the account, by password or by any Google account, exactly as before for the password route. Revoke (Users) kills a leaked link.

## Icon buttons, dark/light theme and table alignment (Task 33), manual checks

No API change (docs/api.md is unchanged). All of this is front end; check it in a real browser (Chrome and Firefox) at desktop width and at 375 px.

- [ ] **Icon buttons.** Every control that used to be a text button is now an icon in a rounded square. Hover one: a dark bubble with its name appears. Press `Tab` to focus one: the same bubble appears with a blue focus ring. `Escape` hides the bubble. At 375 px the bubble of a button at the screen edge stays on screen (it flips to start/end alignment). Each icon button is at least 40 x 40 px.
- [ ] **Names.** With a screen reader (or the browser's accessibility inspector) every button is announced with a specific action, for example "Reset service-account key", "Block alice", "Copy nginx config", "Next step: Service-account key". No button is announced as just "button".
- [ ] **Allowed words.** Only these keep a visible word next to the icon: the final red confirm of a Reset panel ("Yes, reset ..."), the skip-confirmation on the security page, and the primary submit of Setup, Sign in (and its Verify / recovery steps), Sign up, Accept invitation, the TOTP Activate button, and the email-link pages. Everything else is icon only.
- [ ] **No text changes on the button.** Press *Validate and store* / *Re-initialise* / *Save client options*: the button turns into a spinning icon (and is disabled) while the status line next to it says what is happening; the result is read out from the status line. Press a Copy button: the icon turns into a tick for two seconds and "Copied to the clipboard." appears in the message area.
- [ ] **Theme toggle.** The top bar of every page, including Sign in, Sign up, Setup and the invitation / verification pages, has a monitor / sun / moon button. Press it (or Enter while focused): monitor (follow the system) -> sun (light) -> moon (dark) -> monitor. Its name always describes the NEXT state ("Switch to light theme"); a hidden live region says "Theme: light". The whole page, the status colours (green/red/blue), the wizard, banners, confirm panels, code blocks and tooltips change together.
- [ ] **Remembered, no flash.** Choose dark, reload: the page is dark from the first paint (no white flash). Choose the system setting and change the operating system theme: the page follows. In a private window or with site data blocked the toggle still works for the visit and the page renders; the choice is just not remembered.
- [ ] **Table alignment.** Users page with several rows (local / Google, user / admin, active / pending / invited / blocked, 2FA on / off, a long name that wraps): the Type, Role, Status, 2FA chips, Devices, Last seen and the action icons are all vertically centred in their row. Same for Devices (admin user detail), Tokens, Webhook deliveries and the Audit log. The action icons sit in one row, evenly spaced, and wrap to a second line instead of overflowing at 375 px.

## Android: pairing (Task 15), manual checks

Prerequisites: the Android debug build `com.a42r.smsgateway` is installed on the phone (`cd android && ./gradlew assembleDebug`, then `adb install -r app/build/outputs/apk/debug/app-debug.apk`), the server at https://sms.dev.z42z.com has its Firebase service-account and client options configured (Setup wizard, Push), and the phone has Google Play services and internet access.

- [ ] In a browser open https://sms.dev.z42z.com and sign in as the user account `philgersekowski` (Google sign-in, or the password you set).
- [ ] Open Devices, then Pair. A QR code, an 8-character code and a "pairing text" (JSON) appear and expire after 15 minutes.
- [ ] On the phone open SMS Gateway. The Pair screen shows "Scan QR code" and "Enter code manually".
- [ ] Tap "Scan QR code". Read the phone-access rationale and tap Continue. Allow the phone permission (or decline: the app must show a notice and still pair, with no SIM numbers).
- [ ] The system scanner opens (no camera permission prompt). Scan the QR code on the web page.
- [ ] The app switches to the Paired screen showing server `https://sms.dev.z42z.com`, a device id, the FCM project id, "FCM token: present" and "Last error: none".
- [ ] In the web UI the Devices list now shows the phone (name like "Samsung SM-S931B") with its SIMs; reload if needed.
- [ ] Re-use check: tap Unpair in the app, then try scanning the SAME QR code again. The app must show "already used or has expired" (HTTP 410), not a second device.
- [ ] Expired check: wait 15 minutes on a fresh code and scan. The app shows "pairing code has expired".
- [ ] Manual path: create a new code, tap "Enter code manually" and paste the pairing text (a short code alone cannot tell the phone the server address, key or push options). Pairing succeeds as above. Where the app offers host + code (server side ready: `GET /api/v1/device/bootstrap` serves the server key and push options publicly), enter `https://sms.dev.z42z.com` and the 8-character code instead; pairing succeeds as above.
- [ ] Unpair: tap Unpair and confirm. The app returns to the Pair screen. The device is NOT removed from the server by this: remove it in Devices in the web UI.
- [ ] Error text check: with Wi-Fi and mobile data off, pair attempts show "Cannot reach the server".

## Android: receive and send (Task 16), manual checks

Prerequisites: the phone is paired (previous section) and the server's Push wizard is done. **Use your OWN number as the recipient for every send below.** The debug APK declares `SEND_SMS`; the app is distributed outside Google Play (Play's SMS permission policy would not allow this app), so on Android 13+ a sideloaded install may need App info, the three-dot menu, "Allow restricted settings" before the SMS permission can be granted.

- [ ] Paired screen: "Sending SMS: not allowed" with an "Allow sending SMS" button. Tap it, read the rationale, Continue, Allow. The row turns "allowed". "Last doorbell: never", "Last job: none".
- [ ] **Denied path first (optional).** Leave SMS not allowed. In the web UI create an API token (Tokens, scope `send`) as `philgersekowski`, then `curl -sS -X POST https://sms.dev.z42z.com/api/v1/messages -H "Authorization: Bearer <token>" -H 'Content-Type: application/json' -d '{"to":"<YOUR NUMBER, +E.164>","text":"gw denied test 1"}'` returns 202 with a job. Within seconds the job shows `failed` with reason `permission_denied` in the web app; no SMS arrives; the phone shows "Last job: failed". Then grant the permission.
- [ ] **Happy path.** Same curl with a unique text, e.g. `"gw test <time>"`. Watch the phone: with the screen off and the app in the background, the SMS leaves within a few seconds (a minimal "SMS Gateway / Working" notification may flash; it never shows the recipient or text). You receive it on your own number. In the web app the job goes queued, leased, sent, then delivered (delivery can lag or never arrive on some carriers; sent is enough). Paired screen: "Last doorbell" has a time and "Last job" shows delivered or sent.
- [ ] **Long / emoji text.** Send a 200-character text and one containing an emoji. You receive them as one message each (multipart), the job reports the part counts, and the state ends sent or delivered once, not per part.
- [ ] **Idempotency.** Repeat the first curl with the header `Idempotency-Key: k1` twice: one SMS only.
- [ ] **Bad input.** `to` that is not a valid number returns 422 from the server; nothing is sent.
- [ ] **Wrong-server doorbell is ignored.** Nothing to do by hand; covered by unit tests. (Doorbells are only ever accepted from the paired server URL.)
- [ ] **Doze test.** With the phone paired and the screen off, from the computer run `adb shell dumpsys battery unplug`, `adb shell dumpsys deviceidle force-idle` (the phone enters deep Doze), then send via curl as above. High-priority FCM should still wake the app and the SMS leave (it may be delayed by up to a minute). Restore with `adb shell dumpsys deviceidle unforce` and `adb shell dumpsys battery reset`. Also try `adb shell am set-inactive com.a42r.smsgateway true` (app standby bucket), send again, then `adb shell am set-inactive com.a42r.smsgateway false`. Record the delay you observe.
- [ ] **Kill mid-send (at-most-once).** Send a text, then immediately `adb shell am force-stop com.a42r.smsgateway`. Expected: at most one SMS arrives, never two; the job ends `unknown` (or `failed: interrupted`, or sent) in the web app and is never re-sent. A force-stopped app receives no FCM until it is opened again.
- [ ] **Offline.** Airplane mode, send via curl, turn airplane mode off: the queued job is delivered within a minute of FCM returning, or ends `expired` after the server TTL; never duplicated.
- [ ] **Unpaired / revoked.** Remove the device in the web UI, then send: the server answers 409 `no_connected_device` (and the Send button on the web is disabled with an explanation). If you disable your user while the phone is paired the next pull gets 401 and the Paired screen shows "The server no longer accepts this phone (401). Re-pair it."
- [ ] **Known gap.** If Google rotates the phone's FCM token (reinstall, clear data) the new token is kept on the phone only: the server has no endpoint to update it yet, so re-pair the phone if doorbells stop arriving.

## Phone sign-in (web side), manual checks

Server: phone sign-in switched on under Settings, Authentication, step 6 (needs push). A user with a paired phone running an
app version that supports sign-in approval. Hardware steps for the phone are in the design spec §11.

- [ ] **Admin step 6.** With push not configured the switch is disabled and a note links to Push messaging. With push: tick
  *Offer phone sign-in on the login page*, Save: "Saved", the status says on, the four counts show numbers only.
- [ ] **Login tabs.** `/login` opens on **Phone** (a full-width segmented control). **Password** holds username/password, the
  two-factor step and the Google button. Arrow keys move between the tabs, Home/End jump, a click focuses the first field.
  With JavaScript off the page shows the password form exactly as before. With phone sign-in off there are no tabs.
- [ ] **Happy path.** Type the account email, *Send to my phone*: "Sign-in pending", a large 2-digit number, "Expires in 1:59"
  counting down, *Resend to my phone* disabled for 30 s. Approve on the phone with the same number: the browser lands on `/`.
- [ ] **Refusals.** Pick a wrong number on the phone: "The sign-in was refused on your phone." with *Start again*. Three
  refusals within an hour: phone sign-in is paused for an hour (audit `auth.phone.suspended`, an email when SMTP is set up);
  password sign-in still works.
- [ ] **Expiry.** Do nothing for 2 minutes: "The request expired. Start again."; *Start again* works.
- [ ] **Two-factor.** On an account with two-factor, approve with the fingerprint setting off: the browser asks for the
  authenticator code (or a recovery code), then signs in. With the fingerprint used, no code is asked.
- [ ] **No enumeration.** An unknown email, an unknown number and a known account without an approving phone look identical
  (same panel, same timing, nothing rings).
- [ ] **Account security.** *Phone sign-in* card: save a mobile number (password, plus the code with two-factor), it shows in
  E.164; another account cannot save the same number ("already used"). The approving phones are listed by name.
- [ ] **375 px, dark.** No horizontal scroll on the login page, the waiting panel, the TOTP step, step 6 and the security card.


## Conversations, Contacts, MMS and the browser extension (task 72), manual checks

Conversations page
- [ ] Open a thread over 50 messages: the newest are shown, "Load earlier" adds older ones above without moving the view.
- [ ] Play a video or audio attachment, then send yourself a text: the playback is not interrupted when the new message arrives.
- [ ] Open a picture in the lightbox, press Esc: focus returns to that picture's message.
- [ ] Hide the tab for over a minute (switch tabs), come back: the page catches up (Network tab: the events stream closed while hidden and reopened).

MMS (Beta)
- [ ] Attach by button, drag-and-drop and paste: chips show progress and the carrier-limit meter; Remove works.
- [ ] Switch to another conversation while files are staged: the draft stays with the first conversation. Closing the tab asks to confirm.
- [ ] Send, then check the phone sends an MMS and the thread shows the attachments.

Contacts page
- [ ] Add, edit and delete a contact; with the Edit contacts permission the phone's address book follows; without it the page says so.
- [ ] Escape in the composer with staged files asks before discarding.

Browser extension (Chrome and Firefox 128 or newer)
- [ ] Load unpacked with no manifest warnings (Firefox: about:debugging; the host permission key is `optional_host_permissions`).
- [ ] Save an `http://` server on a public host: refused with the plain-http message. `http://192.168.x.x` and `http://localhost` are accepted.
- [ ] Save a new server with the old token still in the field: refused until a token for the new server is entered.
- [ ] Double click Send: one SMS. A thread over 50 messages shows the newest. A message with U+202E shows the visible marker. An MMS entry shows "[Picture message]".
