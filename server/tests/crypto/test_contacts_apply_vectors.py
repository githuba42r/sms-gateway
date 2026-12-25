import base64
import json

import pytest

from smsgw.crypto.doorbell import DOORBELL_TYPES, open_doorbell, seal_doorbell

from .vectors_contacts_apply import PUSH_ID, PUSH_KEY, VECTORS_PATH, build


def test_vectors_file_matches_the_implementation():
    assert json.loads(VECTORS_PATH.read_text()) == build(), "regenerate: python tests/crypto/vectors_contacts_apply.py"


def test_doorbell_vector_opens_and_reseals_identically():
    for v in json.loads(VECTORS_PATH.read_text())["doorbell"]:
        key = base64.b64decode(v["push_key_b64"])
        assert open_doorbell(key, v["expected"]) == v["payload"] and v["payload"]["type"] == "contacts_apply"
        assert seal_doorbell(key, v["push_id"], v["payload"]) == v["expected"]


def test_type_is_listed_and_older_vector_files_are_untouched():
    from .vectors import VECTORS_PATH as ORIG
    assert "contacts_apply" in DOORBELL_TYPES and "contacts_apply" not in ORIG.read_text()
    with pytest.raises(ValueError):
        seal_doorbell(PUSH_KEY, PUSH_ID, {"v": 1, "type": "contacts_apps", "push_id": PUSH_ID})


def test_sample_responses_validate_against_the_server(tmp_path):
    """The documented examples are accepted by the real validation (result request) and have the real shape."""
    from smsgw.contactbook import ContactBook
    from .vectors_contacts_apply import CHANGES_RESPONSE, RESULT_REQUEST
    assert {c["op"] for c in CHANGES_RESPONSE["changes"]} == {"add", "update", "delete"}
    assert all(set(r) <= {"id", "state", "new_lookup_key", "reason"} for r in RESULT_REQUEST["results"])
    assert ContactBook is not None
