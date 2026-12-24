import base64
import json

import pytest

from smsgw.crypto.doorbell import DOORBELL_TYPES, open_doorbell, seal_doorbell

from .vectors_unpair import PUSH_ID, PUSH_KEY, VECTORS_PATH, build


def test_vectors_file_matches_the_implementation():
    assert json.loads(VECTORS_PATH.read_text()) == build(), "regenerate: python tests/crypto/vectors_unpair.py"


def test_vectors_open_and_reseal_identically():
    for v in json.loads(VECTORS_PATH.read_text())["doorbell"]:
        key = base64.b64decode(v["push_key_b64"])
        assert open_doorbell(key, v["expected"]) == v["payload"] and v["payload"]["type"] == "unpair"
        assert seal_doorbell(key, v["push_id"], v["payload"]) == v["expected"]


def test_other_vector_files_are_untouched_and_do_not_mention_unpair():
    from .vectors import VECTORS_PATH as ORIG
    from .vectors_contacts import VECTORS_PATH as CONTACTS
    assert "unpair" not in ORIG.read_text() and "unpair" not in CONTACTS.read_text()


def test_unpair_is_listed_and_unknown_still_refused():
    assert "unpair" in DOORBELL_TYPES
    with pytest.raises(ValueError):
        seal_doorbell(PUSH_KEY, PUSH_ID, {"v": 1, "type": "bogus", "push_id": PUSH_ID})
