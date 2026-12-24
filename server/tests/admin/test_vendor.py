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
