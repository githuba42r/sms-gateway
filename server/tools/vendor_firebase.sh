#!/usr/bin/env bash
# Reproducibly vendors the Firebase JS Auth SDK (modular build, tree-shaken, bundled with esbuild) as ONE
# self-contained file served from our own origin: smsgw/web/static/vendor/firebase/firebase-auth.bundle.js
# (the login page never loads scripts from a CDN). Needs node + npm and network access. Re-run to upgrade by
# changing the pinned versions below, then commit the bundle, its .sha256 and LICENSE.
set -euo pipefail

FIREBASE_VERSION="${FIREBASE_VERSION:-13.4.0}"
ESBUILD_VERSION="${ESBUILD_VERSION:-0.28.2}"

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="$here/../smsgw/web/static/vendor/firebase"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp "$here/firebase_entry.js" "$work/entry.js"
cd "$work"
npm init -y >/dev/null
# --ignore-scripts: no package install hook runs on this machine
npm install --no-audit --no-fund --ignore-scripts --save-exact "firebase@$FIREBASE_VERSION" "esbuild@$ESBUILD_VERSION" >/dev/null
./node_modules/.bin/esbuild entry.js --bundle --minify --format=iife --target=es2019 --legal-comments=none \
  --define:process.env.NODE_ENV=\"production\" --outfile=firebase-auth.bundle.js >/dev/null

mkdir -p "$out"
cp firebase-auth.bundle.js "$out/firebase-auth.bundle.js"
# The firebase npm packages declare Apache-2.0 but ship no LICENSE file: write a notice plus the verbatim standard
# Apache-2.0 text (taken from the web-vitals dependency of the same Google tree, whose LICENSE is the unmodified text).
{ printf 'Firebase JS SDK (firebase@%s), Copyright Google LLC, licensed under the Apache License 2.0.\n' "$FIREBASE_VERSION"
  printf 'Bundled by tools/vendor_firebase.sh. The licence text follows.\n\n'
  cat node_modules/web-vitals/LICENSE; } > "$out/firebase.LICENSE"
( cd "$out" && sha256sum firebase-auth.bundle.js > firebase-auth.bundle.js.sha256 )
printf 'firebase=%s\nesbuild=%s\n' "$FIREBASE_VERSION" "$ESBUILD_VERSION" > "$out/VERSION"
echo "vendored firebase@$FIREBASE_VERSION -> $out"
cat "$out/firebase-auth.bundle.js.sha256"
