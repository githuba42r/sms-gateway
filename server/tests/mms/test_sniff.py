"""MMS §3.3: the magic-byte table (shared vectors in docs/test-vectors-mms.json) and the type/name policies."""
import hashlib
import json
from pathlib import Path

import pytest

from smsgw.mms import (OCTET, MmsError, check_upload_type, clean_name, content_disposition, inbound_type, parse_caps,
                       parse_mms_limits, sniff)

VECTORS = json.loads((Path(__file__).resolve().parents[3] / "docs" / "test-vectors-mms.json").read_text())


@pytest.mark.parametrize("v", VECTORS["sniff"], ids=lambda v: v["name"])
def test_sniff_vectors(v):
    data = bytes.fromhex(v["hex"])
    assert sniff(data) == v["family"]
    if "content_type" in v:            # a declared type that agrees with the bytes is what an inbound part keeps
        assert inbound_type(v["content_type"], data) == v["content_type"]


@pytest.mark.parametrize("v", VECTORS["device_msg_id"], ids=lambda v: v["input"])
def test_device_msg_id_vectors_are_sha256_of_the_documented_input(v):
    want = (f"mms-v1|{v['direction']}|{v['m_id']}" if v["m_id"]
            else f"mms-v1p|{v['direction']}|{v['provider_id']}|{v['date_s']}")      # same rule as the phone's MmsKey
    assert v["input"] == want
    assert hashlib.sha256(want.encode()).hexdigest() == v["device_msg_id"]
    assert len(v["device_msg_id"]) == 64                       # fits device_msg_id (<= 128) and the part URL


def test_vectors_file_shape():
    assert isinstance(VECTORS["description"], str) and VECTORS["sniff"] and VECTORS["device_msg_id"]
    assert VECTORS["pdu_encode"] and VECTORS["send_conf"]          # the phone's encoder vectors live in the same file


def test_script_capable_types_never_survive_inbound():
    for declared, data in (("image/svg+xml", b"<svg/>"), ("text/html", b"<html>"), ("application/xml", b"<?xml?>"),
                           ("application/javascript", b"alert(1)"), ("image/jpeg", b"<svg/>"), ("", b"\x00\x01")):
        assert inbound_type(declared, data) == OCTET, declared
    assert inbound_type("application/octet-stream", b"\xff\xd8\xff\xe0") == "image/jpeg"
    assert inbound_type("audio/x-m4a", b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00") == "audio/mp4"
    assert inbound_type("text/plain", b"BEGIN:VCARD\r\n") == "text/plain"


def test_upload_type_policy():
    assert check_upload_type("IMAGE/JPEG; q=1", b"\xff\xd8\xff") == "image/jpeg"
    with pytest.raises(MmsError) as e:
        check_upload_type("image/jpeg", b"\x00\x00\x00\x18ftypheic")
    assert e.value.code == "unsupported_type"


def test_names_and_disposition():
    assert clean_name("a/b\\c\x00d.jpg") == "a_b_cd.jpg"
    assert clean_name("...hidden") == "hidden"
    assert clean_name("   ") is None and clean_name(None) is None
    assert clean_name("x" * 300) == "x" * 100
    cd = content_disposition("text/html", 'e"v\'il.html')
    assert cd.startswith("attachment; ") and 'filename="e_v_il.html"' in cd and "filename*=UTF-8''e%22v%27il.html" in cd
    assert content_disposition("image/png", None).startswith('inline; filename="attachment.png"')


def test_caps_and_limits_parsing():
    assert parse_caps(None) is None
    assert parse_caps(["mms_send", "x", "mms_recv", "mms_send"]) == '["mms_recv", "mms_send"]'
    for bad in ("mms_send", [1], ["x" * 33], ["a"] * 17):
        with pytest.raises(ValueError):
            parse_caps(bad)
    assert parse_mms_limits([{"subscription_id": 1, "mms_max_bytes": 1048576}, {"subscription_id": 2}]) == {1: 1048576, 2: None}
    for bad in (0, -1, True, "1", 2 ** 31):
        with pytest.raises(ValueError):
            parse_mms_limits([{"subscription_id": 1, "mms_max_bytes": bad}])
