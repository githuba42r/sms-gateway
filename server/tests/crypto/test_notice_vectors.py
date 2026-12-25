import base64
import json

from smsgw.crypto.doorbell import DOORBELL_TYPES, open_doorbell, seal_doorbell

from .vectors_notice import VECTORS_PATH, build


def test_vectors_file_matches_the_server_ring():
    assert json.loads(VECTORS_PATH.read_text()) == build(), "regenerate: python tests/crypto/vectors_notice.py"


def test_vectors_open_and_reseal_identically():
    [v] = json.loads(VECTORS_PATH.read_text())["doorbell"]
    key = base64.b64decode(v["push_key_b64"])
    p = open_doorbell(key, v["expected"])
    assert p == v["payload"] and p["type"] == "notice" and p["kind"] == "number_conflict" and isinstance(p["ts"], int)
    assert set(p) == {"v", "type", "server_url", "push_id", "challenge_key", "kind", "ts"}       # nothing personal
    assert p["push_id"].startswith("notice-")
    assert seal_doorbell(key, v["push_id"], v["payload"]) == v["expected"]


def test_notice_is_listed_and_older_vector_files_are_untouched():
    assert "notice" in DOORBELL_TYPES
    from .vectors import VECTORS_PATH as ORIG
    from .vectors_unpair import VECTORS_PATH as UNPAIR
    assert '"notice"' not in ORIG.read_text() and '"notice"' not in UNPAIR.read_text()
