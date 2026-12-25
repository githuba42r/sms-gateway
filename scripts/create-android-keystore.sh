#!/usr/bin/env bash
# Create the SMS Gateway release signing key (a PKCS12 keystore with one RSA 4096 key, valid ~100 years).
#
#   scripts/create-android-keystore.sh [--github] [--local] [--dir DIR]
#
#   (default)   write DIR/sms-gateway-release.jks and DIR/keystore.properties (mode 0600), print the certificate fingerprints
#   --github    also store the four ANDROID_* secrets on the GitHub repository (needs `gh auth login`); the release workflow reads them
#   --local     also write android/keystore.properties (gitignored) pointing at the keystore, so ./gradlew assembleRelease signs locally
#   --dir DIR   where the key lives (default: $KEYSTORE_DIR or /home/philg/tank/Android/Keystores/SMS-Gateway, next to the other projects' keys)
#
# It never overwrites an existing key: losing or replacing the key means every installed copy of the app must be uninstalled
# before an update can be installed. Back the directory up. Passwords are random and live only in keystore.properties and the
# GitHub secrets; nothing is printed except the public certificate fingerprints.
set -euo pipefail

REPO=${GITHUB_REPOSITORY:-githuba42r/sms-gateway}
DIR=${KEYSTORE_DIR:-/home/philg/tank/Android/Keystores/SMS-Gateway}
ALIAS=smsgateway
JKS_NAME=sms-gateway-release.jks
github=false; local_props=false

while [ $# -gt 0 ]; do
  case "$1" in
    --github) github=true ;;
    --local)  local_props=true ;;
    --dir)    DIR=${2:?--dir needs a directory}; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

command -v keytool >/dev/null || { echo "keytool (a JDK) is required" >&2; exit 1; }
command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }
$github && { command -v gh >/dev/null || { echo "gh is required for --github" >&2; exit 1; }; }

umask 077
mkdir -p "$DIR"
JKS="$DIR/$JKS_NAME"; PROPS="$DIR/keystore.properties"

if [ -e "$JKS" ] || [ -e "$PROPS" ]; then
  echo "refusing to overwrite an existing key in $DIR (move it away deliberately if you really mean to replace it)" >&2
  exit 1
fi

PASS=$(openssl rand -base64 36 | tr -d '/+=\n' | cut -c1-28)
keytool -genkeypair -keystore "$JKS" -storetype PKCS12 -alias "$ALIAS" -keyalg RSA -keysize 4096 -validity 36500 \
  -storepass "$PASS" -keypass "$PASS" -dname "CN=SMS Gateway, O=a42r" >/dev/null 2>&1
chmod 600 "$JKS"
printf 'storeFile=%s\nstorePassword=%s\nkeyAlias=%s\nkeyPassword=%s\n' "$JKS" "$PASS" "$ALIAS" "$PASS" > "$PROPS"
chmod 600 "$PROPS"

echo "created $JKS"
echo "created $PROPS"
keytool -list -v -keystore "$JKS" -storepass "$PASS" -alias "$ALIAS" 2>/dev/null | grep -E 'SHA1:|SHA256:' | sed 's/^ *//'

if $local_props; then
  here=$(cd "$(dirname "$0")/.." && pwd)
  cp "$PROPS" "$here/android/keystore.properties"; chmod 600 "$here/android/keystore.properties"
  echo "wrote android/keystore.properties (gitignored)"
fi

if $github; then
  base64 -w0 "$JKS" | gh secret set ANDROID_KEYSTORE_BASE64 -R "$REPO"
  printf '%s' "$PASS" | gh secret set ANDROID_KEYSTORE_PASSWORD -R "$REPO"
  printf '%s' "$PASS" | gh secret set ANDROID_KEY_PASSWORD -R "$REPO"
  printf '%s' "$ALIAS" | gh secret set ANDROID_KEY_ALIAS -R "$REPO"
  echo "stored ANDROID_KEYSTORE_BASE64, ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS, ANDROID_KEY_PASSWORD on $REPO"
fi
