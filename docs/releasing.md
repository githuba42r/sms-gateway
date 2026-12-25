# Releasing

One tag builds everything and deploys the server. The workflows are in `.github/workflows/`:

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | push / PR to `main`, and called by `release.yml` | server (pytest) and web (node) tests, extension tests and build, Android unit tests and lint |
| `release.yml` | tag `v*`, or manual dispatch | tests, then: signed APK, container image `ghcr.io/githuba42r/sms-gateway`, Chrome and Firefox packages, one GitHub Release with the APK and extension zips, and a deploy of the server and web app |
| `deploy-website.yml` | push to `main` touching `website/`, or manual | rsyncs `website/` to https://sms-gateway.a42r.com/ |

## Cutting a release

```
./bump_version.sh patch        # or minor / major; edits version.properties, bumps VERSION_CODE, commits
git tag -a vX.Y.Z -m vX.Y.Z    # must equal version.properties; annotated, because --follow-tags skips lightweight tags
git push --follow-tags
```

A release candidate is tagged `vX.Y.Z-rc.N`, where `X.Y.Z` is the **next** patch after `version.properties`
(the file is not edited for an RC). RCs build and publish as GitHub pre-releases and push the image, but are
not deployed unless you run the workflow manually with `deploy` ticked. `latest` only moves for stable tags.

Manual dispatch with an empty `tag` is a build-only run; `dry_run` builds a tag without publishing or deploying.

## Deploying the server

`deploy` runs `ssh sms-gateway-deploy@host "deploy <version>"`. The CI key can run only that forced command
(`/usr/local/bin/sms-gateway-deploy`): it pulls the image, restarts `sms-gateway.service`, waits for `/healthz` and
rolls back by itself if the new version does not come up. By hand: `ssh ... status`, `ssh ... rollback`.
The host-side files are in `deploy/oracle/` (units, sudoers, nginx vhosts, env example, README).

## Repository secrets and variables

| Name | Used by | Purpose |
|---|---|---|
| `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD` | release | the release signing key, created by `scripts/create-android-keystore.sh --github --local` into a directory you choose with `KEYSTORE_DIR` (default `~/.android/sms-gateway-keystore`; it writes `sms-gateway-release.jks` + `keystore.properties`). **Back the directory up**: losing it means users must uninstall to update. The release job refuses an APK signed with the debug key and prints the signing certificate's SHA-256 in its summary |
| `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS` | release (deploy) | forced-command key for the server deploy |
| `WEBSITE_DEPLOY_HOST`, `_USER`, `_SSH_KEY`, `_KNOWN_HOSTS` | deploy-website | rrsync-restricted key for the static site |
| `RELEASE_NOTIFY_EMAIL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` | release (notify), deploy-website | email on publication and on any failure (set with `scripts/set-notify-secrets.sh`; same names as the other a42r projects; a personal GitHub account has no account-level secrets, so each repo holds its own copy). Without them the workflows run and just send no mail |
| `CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_API_TOKEN` | deploy-website (optional) | cache purge |
| `CHROME_CLIENT_ID`, `CHROME_CLIENT_SECRET`, `CHROME_REFRESH_TOKEN`, `CHROME_PUBLISHER_ID`, `CHROME_EXTENSION_ID`; variable `CHROME_STORE_ENABLED=true` | release (chrome-store) | **placeholder** until the Chrome Web Store project exists |
| `WEB_EXT_API_KEY`, `WEB_EXT_API_SECRET`; variable `FIREFOX_STORE_ENABLED=true` | release (firefox-store) | **placeholder** until the AMO listing exists |

The Play Store is not used: Google Play restricts the SMS permissions, so the APK is distributed as a GitHub Release asset.
The release build has no default Firebase project; each server supplies its own FCM options at pairing.
