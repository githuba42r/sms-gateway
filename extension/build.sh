#!/usr/bin/env bash
# Usage: ./build.sh chrome|firefox [version]  ->  dist/<target>/ (load unpacked / about:debugging) and dist/<target>.zip
# The manifest version is stamped from the argument, else $EXT_VERSION, else ../version.properties (CI passes the release tag's version).
# Browsers only accept numeric dotted versions, so an rc tag (0.2.1-rc.1) becomes 0.2.1 and, on Chrome, version_name keeps the full text.
set -euo pipefail
t="${1:?chrome|firefox}"; cd "$(dirname "$0")"
v="${2:-${EXT_VERSION:-}}"
if [ -z "$v" ]; then
  p() { sed -n "s/^$1=//p" ../version.properties; }
  v="$(p MAJOR).$(p MINOR).$(p PATCH)"
fi
d="dist/$t"; mkdir -p "$d"; cp -r src icons "$d/"; cp "manifest.$t.json" "$d/manifest.json"
python3 - "$d/manifest.json" "$v" "$t" <<'PY'
import json, re, sys
path, full, target = sys.argv[1:4]
core = re.match(r"^\d+\.\d+\.\d+", full)
if not core: sys.exit("bad version: " + full)
m = json.load(open(path))
m["version"] = core.group(0)
if target == "chrome" and full != core.group(0): m["version_name"] = full
json.dump(m, open(path, "w"), indent=2); open(path, "a").write("\n")
PY
(cd "$d" && zip -qr -FS "../$t.zip" .)
echo "built $d (version $v)"
