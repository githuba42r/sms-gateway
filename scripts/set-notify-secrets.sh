#!/usr/bin/env bash
# Store the build-notification mail settings as GitHub Actions secrets on this repository (the names the other a42r projects use):
#   RELEASE_NOTIFY_EMAIL SMTP_HOST SMTP_PORT SMTP_USER SMTP_PASS SMTP_FROM
# GitHub has no account-level Actions secrets for a personal account, and it never returns a secret's value, so they cannot be
# copied from another repository: type them here (the password is read without echo), or export them first:
#   RELEASE_NOTIFY_EMAIL=... SMTP_HOST=... SMTP_PORT=465 SMTP_USER=... SMTP_PASS=... SMTP_FROM=... scripts/set-notify-secrets.sh
set -euo pipefail
REPO=${GITHUB_REPOSITORY:-githuba42r/sms-gateway}
command -v gh >/dev/null || { echo "gh is required" >&2; exit 1; }
ask() { local n=$1 secret=${2:-} v=${!1:-}
  if [ -z "$v" ]; then
    if [ "$secret" = secret ]; then read -r -s -p "$n: " v; echo; else read -r -p "$n: " v; fi
  fi
  [ -n "$v" ] || { echo "$n is required" >&2; exit 1; }
  printf '%s' "$v" | gh secret set "$n" -R "$REPO"
}
ask RELEASE_NOTIFY_EMAIL; ask SMTP_HOST; ask SMTP_PORT; ask SMTP_USER; ask SMTP_PASS secret; ask SMTP_FROM
echo "stored the six notification secrets on $REPO"
