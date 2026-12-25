#!/usr/bin/env bash
# Usage: ./bump_version.sh [patch|minor|major]   (default: patch)
# Edits version.properties (MAJOR/MINOR/PATCH, and VERSION_CODE + 1 on every bump) and commits it.
# Releasing is then:  git tag -a vX.Y.Z -m vX.Y.Z && git push --follow-tags   (see docs/releasing.md)
set -euo pipefail
cd "$(dirname "$0")"
kind="${1:-patch}"
prop() { sed -n "s/^$1=//p" version.properties; }
major=$(prop MAJOR); minor=$(prop MINOR); patch=$(prop PATCH); code=$(prop VERSION_CODE)
case "$kind" in
  patch) patch=$((patch + 1)) ;;
  minor) minor=$((minor + 1)); patch=0 ;;
  major) major=$((major + 1)); minor=0; patch=0 ;;
  *) echo "usage: $0 [patch|minor|major]" >&2; exit 2 ;;
esac
code=$((code + 1))
printf 'MAJOR=%s\nMINOR=%s\nPATCH=%s\nVERSION_CODE=%s\n' "$major" "$minor" "$patch" "$code" > version.properties
git add version.properties
git commit -q -m "chore: bump version to ${major}.${minor}.${patch}"
echo "version ${major}.${minor}.${patch} (code ${code}); now: git tag -a v${major}.${minor}.${patch} -m v${major}.${minor}.${patch} && git push --follow-tags"
