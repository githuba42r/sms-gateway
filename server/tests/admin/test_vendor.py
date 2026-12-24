"""The vendored Firebase JS SDK bundle (tools/vendor_firebase.sh)."""
from smsgw.api import web


def test_firebase_sdk_is_vendored_with_license_and_matching_checksum(env):
    import hashlib
    d = web.WEB_DIR / "static" / "vendor" / "firebase"
    bundle = d / "firebase-auth.bundle.js"
    assert web.firebase_sdk_available() and bundle.is_file()
    recorded = (d / "firebase-auth.bundle.js.sha256").read_text().split()[0]
    assert recorded == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert "Apache License" in (d / "firebase.LICENSE").read_text()
    c = env.app.test_client()
    assert c.get("/static/vendor/firebase/firebase-auth.bundle.js").status_code == 200
    assert b"SGFirebase" in bundle.read_bytes()


def test_vendoring_inputs_are_pinned_and_licences_complete():
    import json
    from pathlib import Path
    tools = Path(__file__).parents[2] / "tools"
    script = (tools / "vendor_firebase.sh").read_text()
    assert "\nnpm ci " in script and "\nnpm install " not in script
    assert "--legal-comments=eof" in script and "--check" in script and "APACHE-2.0.txt" in script
    lock = json.loads((tools / "vendor" / "package-lock.json").read_text())
    assert lock["lockfileVersion"] >= 2 and "node_modules/firebase" in lock["packages"]
    assert all(v.get("integrity") for k, v in lock["packages"].items() if k and not v.get("link"))
    assert "Apache License" in (tools / "APACHE-2.0.txt").read_text()
    lic = (web.WEB_DIR / "static" / "vendor" / "firebase" / "firebase.LICENSE").read_text()
    assert "ISC" in lic and "Jake Archibald" in lic and "0BSD" in lic and "Microsoft Corporation" in lic
    assert "Apache License" in lic


def test_vendor_script_check_mode_verifies_the_recorded_sha():
    """Needs node, npm and network: opt in with VENDOR_NETWORK_TEST=1 (it was run by hand for this task)."""
    import os
    import subprocess
    from pathlib import Path
    import pytest
    if os.environ.get("VENDOR_NETWORK_TEST") != "1":
        pytest.skip("set VENDOR_NETWORK_TEST=1 (needs npm + network)")
    r = subprocess.run([str(Path(__file__).parents[2] / "tools" / "vendor_firebase.sh"), "--check"],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
