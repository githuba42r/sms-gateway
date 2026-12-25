#!/usr/bin/env bash
# Usage: ./build.sh chrome|firefox  ->  dist/<target>/ (load unpacked / about:debugging) and dist/<target>.zip
set -euo pipefail
t="${1:?chrome|firefox}"; cd "$(dirname "$0")"
d="dist/$t"; mkdir -p "$d"; cp -r src icons "$d/"; cp "manifest.$t.json" "$d/manifest.json"
(cd "$d" && zip -qr "../$t.zip" .)
echo "built $d"
