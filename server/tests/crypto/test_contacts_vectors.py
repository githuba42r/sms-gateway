import base64
import json

import pytest

from smsgw.crypto.doorbell import DOORBELL_TYPES, open_doorbell, seal_doorbell

from .vectors_contacts import PUSH_ID, PUSH_KEY, VECTORS_PATH, build


def test_vectors_file_matches_the_implementation():
    assert json.loads(VECTORS_PATH.read_text()) == build(), "regenerate: python tests/crypto/vectors_contacts.py"


def test_vectors_open_and_reseal_identically():
    for v in json.loads(VECTORS_PATH.read_text())["doorbell"]:
        key = base64.b64decode(v["push_key_b64"])
        assert open_doorbell(key, v["expected"]) == v["payload"] and v["payload"]["type"] == "contacts"
        assert seal_doorbell(key, v["push_id"], v["payload"]) == v["expected"]


def test_original_vectors_file_is_untouched_and_has_no_contacts_type():
    from .vectors import VECTORS_PATH as ORIG
    assert "contacts" not in ORIG.read_text()


def test_unknown_type_is_refused_and_contacts_is_listed():
    assert "contacts" in DOORBELL_TYPES
    with pytest.raises(ValueError):
        seal_doorbell(PUSH_KEY, PUSH_ID, {"v": 1, "type": "bogus", "push_id": PUSH_ID})
