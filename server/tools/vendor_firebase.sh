#!/usr/bin/env bash
# Reproducibly vendors the Firebase JS Auth SDK (modular build, tree-shaken, bundled with esbuild) as ONE
# self-contained file served from our own origin: smsgw/web/static/vendor/firebase/firebase-auth.bundle.js
# (the login page never loads scripts from a CDN). Needs node + npm and network access.
#
#   tools/vendor_firebase.sh           rebuild and write the bundle, its .sha256, VERSION and firebase.LICENSE
#   tools/vendor_firebase.sh --check   rebuild into a temp dir and verify the bundle's SHA-256 against the recorded
#                                      .sha256 AND that firebase.LICENSE and VERSION equal what a rebuild writes
#                                      (exit 1 on any mismatch; nothing in the repo is changed)
#
# Inputs are pinned by tools/vendor/package.json + tools/vendor/package-lock.json (installed with `npm ci`, no
# install scripts) and tools/firebase_entry.js. To upgrade: change the versions in package.json, run
# `npm install --package-lock-only --ignore-scripts` in tools/vendor, run this script, commit everything.
# Third-party notices that the dependencies embed (@license / legal comments, e.g. idb ISC, tslib 0BSD) are kept at
# the end of the bundle (--legal-comments=eof); the Apache-2.0 text is the committed tools/APACHE-2.0.txt.
set -euo pipefail

mode="build"
case "${1:-}" in
  "") ;;
  --check) mode="check" ;;
  *) echo "usage: $0 [--check]" >&2; exit 2 ;;
esac

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="$here/../smsgw/web/static/vendor/firebase"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp "$here/firebase_entry.js" "$work/entry.js"
cp "$here/vendor/package.json" "$here/vendor/package-lock.json" "$work/"
cd "$work"
# --ignore-scripts: no package install hook runs on this machine
npm ci --no-audit --no-fund --ignore-scripts --loglevel=error >/dev/null
./node_modules/.bin/esbuild entry.js --bundle --minify --format=iife --target=es2019 --legal-comments=eof \
  --define:process.env.NODE_ENV=\"production\" --outfile=firebase-auth.bundle.js >/dev/null

firebase_version="$(node -p 'require("./node_modules/firebase/package.json").version')"
esbuild_version="$(node -p 'require("./node_modules/esbuild/package.json").version')"
built="$(sha256sum firebase-auth.bundle.js | cut -d' ' -f1)"

# The three metadata files are generated into $work/gen first, so --check can compare them with the shipped copies.
gen="$work/gen"
mkdir -p "$gen"
{ printf 'Firebase JS SDK (firebase@%s), Copyright Google LLC, licensed under the Apache License 2.0.\n' "$firebase_version"
  printf 'Bundled by tools/vendor_firebase.sh. The licence text follows. Notices of the other bundled\n'
  printf 'packages follow the Apache text; further legal comments the sources embed are kept at the end of firebase-auth.bundle.js.\n\n'
  cat "$here/APACHE-2.0.txt"
  # Notices of bundled packages whose licences require them to be reproduced (verbatim from the installed packages).
  printf '\n\n======================================================================\n'
  printf 'idb@%s (bundled by firebase/app), ISC licence\n\n' "$(node -p 'require("./node_modules/idb/package.json").version')"
  cat node_modules/idb/LICENSE
  printf '\n\n======================================================================\n'
  printf 'tslib@%s (bundled by firebase/auth), BSD Zero-Clause licence (0BSD)\n\n' "$(node -p 'require("./node_modules/tslib/package.json").version')"
  cat node_modules/tslib/LICENSE.txt; } > "$gen/firebase.LICENSE"
printf 'firebase=%s\nesbuild=%s\n' "$firebase_version" "$esbuild_version" > "$gen/VERSION"

if [ "$mode" = "check" ]; then
  recorded="$(cut -d' ' -f1 "$out/firebase-auth.bundle.js.sha256")"
  shipped="$(sha256sum "$out/firebase-auth.bundle.js" | cut -d' ' -f1)"
  echo "recorded : $recorded"
  echo "rebuilt  : $built"
  echo "shipped  : $shipped"
  bad=0
  for f in firebase.LICENSE VERSION; do
    if cmp -s "$gen/$f" "$out/$f"; then echo "$f: matches a rebuild"; else echo "MISMATCH: $f differs from what a rebuild writes (or is missing)" >&2; bad=1; fi
  done
  if [ "$built" != "$recorded" ] || [ "$shipped" != "$recorded" ]; then
    echo "MISMATCH: the recorded/shipped bundle differs from a rebuild (different node/npm output, changed inputs, or a modified bundle)" >&2
    bad=1
  fi
  if [ "$bad" = 0 ]; then
    echo "OK: the shipped bundle, firebase.LICENSE and VERSION are the reproducible build of firebase@$firebase_version"
    exit 0
  fi
  exit 1
fi

mkdir -p "$out"
cp firebase-auth.bundle.js "$out/firebase-auth.bundle.js"
cp "$gen/firebase.LICENSE" "$out/firebase.LICENSE"
cp "$gen/VERSION" "$out/VERSION"
( cd "$out" && sha256sum firebase-auth.bundle.js > firebase-auth.bundle.js.sha256 )
echo "vendored firebase@$firebase_version -> $out"
cat "$out/firebase-auth.bundle.js.sha256"
