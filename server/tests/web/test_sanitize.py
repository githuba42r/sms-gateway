import json
import shutil
import subprocess
from pathlib import Path

import pytest

from smsgw.web.sanitize import sanitize_display

ROOT = Path(__file__).resolve().parents[3]
VECTORS = json.loads((ROOT / "docs" / "test-vectors-sanitize.json").read_text())["vectors"]
JS = ROOT / "server" / "smsgw" / "web" / "static" / "sanitize.js"


@pytest.mark.parametrize("v", VECTORS, ids=[v["name"] for v in VECTORS])
def test_python_sanitiser_matches_vectors(v):
    assert sanitize_display(v["input"]) == v["expected"]


def test_sanitiser_is_idempotent_on_output():
    for v in VECTORS:
        assert sanitize_display(v["expected"]) == v["expected"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_twin_matches_the_same_vectors():
    script = ("const s=require(process.argv[1]);const v=JSON.parse(require('fs').readFileSync(process.argv[2],'utf8')).vectors;"
              "const bad=v.filter(x=>s(x.input)!==x.expected).map(x=>x.name);"
              "if(bad.length){console.log(bad.join(','));process.exit(1)}")
    r = subprocess.run(["node", "-e", script, str(JS), str(ROOT / "docs" / "test-vectors-sanitize.json")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_pinned_ranges_cover_this_pythons_unicode_cf():
    import unicodedata
    from smsgw.web.sanitize import CF_RANGES
    missing = [hex(c) for c in range(0x110000)
               if unicodedata.category(chr(c)) == "Cf" and not any(lo <= c <= hi for lo, hi in CF_RANGES)]
    assert not missing, f"Unicode table grew new Cf code points; extend CF_RANGES in both twins: {missing}"
