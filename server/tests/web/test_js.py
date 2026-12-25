"""Runs the DOM-free JS unit tests (api layer, thread merge) under node's built-in test runner."""
import shutil
import subprocess
from pathlib import Path

import pytest

JS_DIR = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_node_unit_tests_pass():
    # explicit files: newer node versions treat a directory argument as a module path
    files = sorted(str(p) for p in JS_DIR.glob("*.test.js"))
    r = subprocess.run(["node", "--test", *files], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
