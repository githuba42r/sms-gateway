# Google account linking, "Google sign-in required" policy and account-details dialog — design

Status: BUILT (v0.2.2). The sections below are the original design; where they differ, the owner's later rulings win:

- Administrators CAN see an account's linked Google emails (admin-edit window), and unlink them; one Google account belongs to exactly one account server-wide; max 5 per account.
- Existing local-only accounts keep local sign-in when "require Google" is on (grandfathered), with a one-time nudge to link Google; administrators always sign in locally at `/admin/login`.
- The "Your account" overview dialog was replaced by one **Account settings** window (the Account security page in a modal) for the header name and the own-record gear; password, email, name, two-factor, Google accounts and sign-in methods are all there.
- **Own changes** (name, username, email, password, two-factor on/off, removing the local password, unlinking Google) need NO current password: with a verified email and working mail each waits for an emailed link and is dropped after 8 hours (`ownchanges.py`, `/approve/<token>`, public, no session). Without a verified email or mail they keep the current-password (+code) check and apply at once.
- **Administrator edits** of another account (display name, username, email (verification link to the new address), password, two-factor off, Google unlink) apply immediately, send no email, and may target other administrators; the last active administrator cannot be blocked or deleted. A Google-only account can get a local password unless "require Google" is on.
- Password strength is shown as three bars (zxcvbn, loaded on first use).

## 1. What is wanted (user's words, 2026-12-26)

1. An invitation sent to an email address, accepted by signing in with Google, must be **recorded against the invited account** as a link to that Google account.
2. A signed-in user can **link one or more Google accounts** to their account and **de-link** them.
3. When Google sign-in is enabled, the administrator can **require Google sign-in instead of local accounts**. Administrators keep local sign-in; the login screen then shows only Google plus a **subtle fallback link to the local administrator login**.

## 2. Where the code is today

- An account has ONE nullable `accounts.external_id` (the Firebase uid). Nothing else about the Google account is stored (not even its email), so the UI cannot say *which* Google account is linked.
- Invitation by Google (`identity.FirebaseIdentity._claim_link` / `_link_invited`) already activates the invited account with `external_id = uid`. So requirement 1 works, but is invisible and limited to one Google account.
- Signup policy (`auth_settings`: `signup_enabled`, `signup_requires_approval`, now presented as Anyone / Admin approval / Invite only) says who may *get an account*, not *how they sign in*.

## 3. Design

### 3.1 Data: `google_links` table (migration 0023)

| column | notes |
|---|---|
| `id` | primary key |
| `account_id` | FK accounts, ON DELETE CASCADE |
| `uid` | Firebase uid, **globally unique** (a Google account belongs to one account) |
| `email_enc` | the Google email at link time, EnvelopeCrypto, aad = `link id + b":google-email"` (shown only to the account owner) |
| `linked_ts`, `last_used_ts` | |
| `via` | `invitation` \| `signup` \| `profile` |

Migration copies every `accounts.external_id` into `google_links` (via=`signup`, no email known, shown as "Google account (linked before emails were recorded)") and the code stops reading `external_id`. The column is left in place, unused, and dropped in a later migration. Sign-in looks the uid up in `google_links`.

### 3.2 Recording on sign-in and invitation (requirement 1)

`_claim_link`, `_link_invited` and first-time Google signup insert a `google_links` row (with the verified Google email, `via`) in the same transaction that activates the account. Each sign-in updates `last_used_ts`. Audit/event: `google.linked` (never the email).

### 3.3 Link / de-link while signed in (requirement 2)

- `GET /api/v1/account/google` → `[{id, email, linked_ts, last_used_ts, via}]`
- `POST /api/v1/account/google` `{id_token}` — session + CSRF. Same verifier as login (audience = project id). Requires `email_verified`. Errors: `google_already_linked` (409, uid on this or another account — one generic code, no account disclosed), `google_link_limit` (409, max 5), `google_disabled` (404).
- `DELETE /api/v1/account/google/<id>` — refused with `last_sign_in_method` (409) when it would leave the account with no way in: no password **and** no other link (and, for a non-admin under 3.4, when it is the last link).
- UI: a "Google accounts" card on the existing Account security page (`/security`): icon-only buttons (link = Google "G", de-link = trash), the same popup flow the login page uses. Deleting an account cascades.

### 3.4 "Require Google sign-in" policy (requirement 3)

New boolean in `auth_settings`: `google_required` (default false). Can be switched on only while Firebase sign-in is enabled and configured (422 `google_not_ready`), and Firebase sign-in cannot be switched off while it is on.

Effects, for every account whose role is not `admin`:
- Login page: only the Google button is shown. A small "Administrator sign-in" text link (`/login?local=1`) reveals the password form. The server enforces the rule; hiding the form is cosmetic.
- `POST /api/v1/auth/login`: after the password is verified, a non-admin who **has a Google link** gets 403 `google_required`; unknown user / wrong password still answer the generic invalid-credentials error (no account oracle).
- Local signup (`/signup`, `POST /api/v1/auth/signup`) is refused with `google_required`; Google signup follows the signup policy (Anyone / Admin approval / Invite only) as today.
- Invitation page (`/invite/<token>`): the password form is replaced by the Google button only.
- Administrators are unaffected (password, TOTP, phone sign-in, break-glass CLI).
- Phone sign-in and API tokens are unaffected.

### 3.5 Existing local-only users (my ruling, please confirm)

When the policy is switched on, non-admin accounts that have **no Google link yet keep local sign-in** ("grandfathered") so nobody is locked out; they see a banner on `/security` asking them to link a Google account. As soon as they link one, local sign-in is refused for them. The Users page shows a "Google linked" indicator and the Authentication step shows "N users still without a Google account". The server never links by email address alone (the existing safety rule stays).

### 3.6 Admin view

Admins see only *whether* an account has a Google link and how many, never the Google email (admin manages the server, not people's data).

## 4. Out of scope

Other identity providers; linking by matching email; changing the Content-Security-Policy; password reset for Google-only accounts (they have no password).

## 5. Testing

Server: migration up/down on SQLite, Postgres and MySQL (CI matrix); repo tests; identity tests (invite claim records link; second Google account; uid clash; last-method guard; limit); route tests for all error codes; login/signup/invite tests under `google_required` (admin exempt, grandfathered, linked). JS: model tests for the security card and login-page state (`?local=1`). Docs: `docs/api.md`, the Authentication wizard step text, README feature list.

## 6. Questions for the owner

1. Grandfathering (3.5) — OK, or should switching the policy on force everyone to re-invite?
2. Full Google email shown to the account owner on `/security` (3.1) — OK, or masked only?
3. Maximum of 5 Google accounts per account — OK?

## 7. Account details dialog and password recovery (added 2026-12-26)

Request: from the user's details, a modal to change the password (old, new, confirmation); the administrator account can hold an email address used for password recovery and other emails; a local account can change its password and switch two-factor (TOTP) on or off.

What already exists (so this is mostly presentation): `/account/security` has Change password (current + new, no confirmation, inline), Email (any account including the administrator; verified by a link), and Two-factor on/off (password + code to turn off). What does NOT exist: a **forgot-password email flow**. Today an administrator password can only be reset from the host CLI; only the two-factor recovery has an email path.

### 7.1 Account details dialog (my interpretation of "show user details")
The signed-in name in the header becomes a button that opens a modal "Your account": username, role, sign-in methods (password / Google links), verified email, two-factor state. Icon-only buttons inside open:
- **Change password** modal: current password, new password, **confirm new password** (client check, server unchanged apart from a required-match check); asks for the authenticator code when two-factor is on; other browsers are signed out as today.
- **Email address** (existing flow, in the dialog): set or change; an unverified or missing address is flagged for administrators with a hint that recovery emails need it.
- **Two-factor**: turn on (QR/secret, existing begin/confirm flow) and off (password + code, existing).
Local-password rows are hidden for accounts without a password (Google-only). `/account/security` stays as the full page.

### 7.2 Password recovery by email (new)
`POST /api/v1/auth/password-reset/request {username_or_email}` always answers 200 (no account oracle) and, when an account with a verified email and a local password matches and SMTP is configured, emails a one-time link (30 min, single use, hashed at rest, kind `password_reset` in `account_tokens`); `POST /api/v1/auth/password-reset/complete {token, new_password, confirm}` sets the password, revokes every session, and asks for the authenticator code when two-factor is on. Rate limited like other auth routes. A "Forgot password?" link on the login page appears only when SMTP is configured. Administrators are included (their recovery email is the one in 7.1). Google-only accounts get no email.

### 7.3 Questions
4. Is "show user details" the header name button (7.1), or did you mean the administrator's Users page? (Admins must not see or change other people's passwords, so I assume the former.)
5. Should the forgot-password flow also apply to administrators (7.2), or stay CLI-only for them?
