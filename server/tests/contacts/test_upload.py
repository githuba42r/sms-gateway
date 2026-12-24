"""Device upload: validation, normalisation, encryption at rest, limits, snapshot swap."""
import json

import pytest
from sqlalchemy import select

from smsgw import contacts as contacts_mod
from smsgw.db import schema as sch

from .conftest import SAMPLE, c, page

N1, N2, N3, N4 = "0412345671", "0412345672", "0412345673", "0412345674"


def raw_rows(w):
    with w.ns.engine.connect() as conn:
        return conn.execute(select(sch.contacts)).all()


def listed(w, **q):
    r = w.get("/api/v1/contacts", query_string=q)
    assert r.status_code == 200, r.json
    return r.json


def names(w, **q):
    return sorted(x["name"] for x in listed(w, **q)["contacts"])


def test_upload_roundtrip_and_response_shape(w):
    r = w.upload(SAMPLE)
    assert r.status_code == 200 and r.json == {"ok": True, "stored": 3, "page_seq": 0}
    out = listed(w)
    assert names(w) == ["Anna Nguyen", "Bob Brown", "Zoë Müller"]
    zoe = next(x for x in out["contacts"] if x["name"] == "Zoë Müller")
    assert zoe["numbers"] == [{"number": "+61412345678", "label": "mobile"}] and zoe["device_id"] == w.dev.device_id
    st = out["synced"][w.dev.device_id]
    assert st["count"] == 3 and st["last_complete_ts"] == int(w.clock.t)


def test_encrypted_at_rest_raw_db_has_no_plaintext(w):
    w.upload(SAMPLE)
    rows = raw_rows(w)
    assert len(rows) == 3
    blob = b"".join(bytes(r.name_enc) + bytes(r.numbers_enc) + r.number_blinds.encode() + r.source_id.encode()
                    for r in rows)
    for needle in (b"Zo", b"Nguyen", b"Brown", b"412345678", b"9374", b"498765432", b"12345", b"mobile"):
        assert needle not in blob, needle
    r0 = rows[0]
    assert w.ns.services.crypto.decrypt(bytes(r0.name_enc), r0.id.encode())     # aad = row id
    with pytest.raises(Exception):
        w.ns.services.crypto.decrypt(bytes(r0.name_enc), rows[1].id.encode())
    blinds = json.loads(r0.number_blinds)
    assert all(len(b) == 64 for b in blinds)


def test_blind_index_is_per_account_and_matches_messages_blind(w):
    w.upload([c("1", "A", "0412345678")])
    row = raw_rows(w)[0]
    expect = w.ns.services.crypto.blind_index(w.acct.id, "+61412345678")
    assert json.loads(row.number_blinds) == [expect]
    assert expect != w.ns.services.crypto.blind_index("someone-else", "+61412345678")


def test_normalisation_validity_and_dedupe(w):
    w.upload([c("1", "Mix", "0412 345 678", "+61412345678", "(04) 1234-5678", "1234", "x-y", "02 9374 4000")])
    got = w.get("/api/v1/contacts?include_invalid=1").json["contacts"][0]
    assert [(n["number"], n["valid"]) for n in got["numbers"]] == [
        ("+61412345678", True), ("1234", False), ("+61293744000", True)]
    default = w.get("/api/v1/contacts").json["contacts"][0]
    assert [n["number"] for n in default["numbers"]] == ["+61412345678", "+61293744000"]
    assert all("valid" not in n for n in default["numbers"])


def test_contact_with_only_invalid_numbers_is_hidden_by_default(w):
    w.upload([c("1", "Short", "1234"), c("2", "NoNum")])
    assert names(w) == []
    assert names(w, include_invalid=1) == ["Short"]      # no usable digits at all -> numberless contact not listed
    assert w.get("/api/v1/contacts").json["synced"][w.dev.device_id]["count"] == 2


def test_same_id_twice_in_page_last_wins(w):
    w.upload([c("1", "Old", "0412345678"), c("1", "New", "0412345678")])
    assert names(w) == ["New"]


BAD = [
    ({"sync_id": "short", "seq": 0, "final": True, "contacts": []}, "bad_sync_id"),
    ({"sync_id": "x" * 65, "seq": 0, "final": True, "contacts": []}, "bad_sync_id"),
    ({"sync_id": "sync-\n0000001", "seq": 0, "final": True, "contacts": []}, "bad_sync_id"),
    ({"sync_id": 12345678, "seq": 0, "final": True, "contacts": []}, "bad_sync_id"),
    ({"sync_id": "sync-00000001", "seq": -1, "final": True, "contacts": []}, "bad_seq"),
    ({"sync_id": "sync-00000001", "seq": True, "final": True, "contacts": []}, "bad_seq"),
    ({"sync_id": "sync-00000001", "seq": "0", "final": True, "contacts": []}, "bad_seq"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": "yes", "contacts": []}, "bad_final"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True, "contacts": {}}, "bad_contacts"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True, "contacts": [5]}, "bad_contact"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "", "name": "n", "numbers": []}]}, "bad_contact_id"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "i" * 129, "name": "n", "numbers": []}]}, "bad_contact_id"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n" * 201, "numbers": []}]}, "bad_name"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "SECRETNAME\x07", "numbers": []}]}, "bad_name"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n", "numbers": [{"number": "041\n2", "label": ""}]}]}, "bad_number"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n", "numbers": [{"number": "", "label": ""}]}]}, "bad_number"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n", "numbers": [{"number": "1" * 41, "label": ""}]}]}, "bad_number"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n", "numbers": [{"number": "0412345678", "label": "l" * 41}]}]},
     "bad_number"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n", "numbers": [{"number": "0412345678", "label": "a\u0000"}]}]},
     "bad_number"),
    ({"sync_id": "sync-00000001", "seq": 0, "final": True,
      "contacts": [{"id": "1", "name": "n", "numbers": [{"number": f"04123456{i:02d}", "label": ""}
                                                          for i in range(21)]}]}, "too_many_numbers"),
]


@pytest.mark.parametrize("body,code", BAD)
def test_422_cases_do_not_echo_content_and_store_nothing(w, body, code):
    r = w.dev.post("/api/v1/device/contacts", body)
    assert r.status_code == 422 and r.json["error"] == code, r.json
    text = r.get_data(as_text=True)
    assert "SECRETNAME" not in text and "0412" not in text
    assert raw_rows(w) == []


def test_422_in_second_item_is_all_or_nothing_and_names_only_the_index(w):
    r = w.upload([c("1", "Good", "0412345678"), {"id": "2", "name": "Bad\x00name", "numbers": []}])
    assert r.status_code == 422 and r.json["detail"] == "contacts[1]"
    assert raw_rows(w) == []


def test_non_object_body_is_400(w):
    assert w.dev.post("/api/v1/device/contacts", [1]).status_code == 400


def test_page_over_500_is_422(w):
    r = w.upload([c(str(i), "n") for i in range(501)])
    assert r.status_code == 422 and r.json["error"] == "too_many_contacts"
    assert w.upload([c(str(i), "n") for i in range(500)]).status_code == 200


def test_body_over_1mb_is_413(w):
    big = [c(str(i), "N" * 200, "0412345678") for i in range(400)]
    big[0]["name"] = "x" * 200
    body = page(big)
    body["pad"] = "p" * (1024 * 1024)
    r = w.dev.post("/api/v1/device/contacts", body)
    assert r.status_code == 413 and r.json["error"] == "payload_too_large"
    assert raw_rows(w) == []


def test_per_device_total_limit_rolls_back_the_page(w, monkeypatch):
    monkeypatch.setattr(contacts_mod, "MAX_CONTACTS_PER_DEVICE", 5)
    assert w.upload([c(str(i), f"n{i}") for i in range(4)], final=False).status_code == 200
    r = w.upload([c(str(i), f"n{i}") for i in range(4, 8)], seq=1, final=False)
    assert r.status_code == 422 and r.json["error"] == "contact_limit_exceeded"
    assert len(raw_rows(w)) == 4                                  # the over-limit page was rolled back
    assert w.upload([c("4", "n4")], seq=1).status_code == 200      # exactly at the limit is fine
    assert len(raw_rows(w)) == 5


def test_upload_rate_limit_12_snapshots_per_hour_then_429(w):
    for i in range(12):
        assert w.upload([c("1", "A")], sync_id=f"sync-{i:08d}").status_code == 200
    r = w.upload([c("1", "A")], sync_id="sync-99999999")
    assert r.status_code == 429 and r.json["error"] == "rate_limited" and int(r.headers["Retry-After"]) >= 1
    # pages of an already started snapshot are not "uploads": a 40-page snapshot must not hit the 12/h limit
    assert w.upload([c("2", "B")], sync_id="sync-00000011", seq=1).status_code == 200
    w.clock.t += 3601
    assert w.upload([c("1", "A")], sync_id="sync-99999999").status_code == 200


def test_rate_limit_is_per_device(w):
    d2 = w.more_device()
    for i in range(12):
        w.upload([c("1", "A")], sync_id=f"sync-{i:08d}")
    assert w.upload([c("1", "A")], sync_id="sync-99999999").status_code == 429
    assert w.upload([c("1", "A")], dev=d2, sync_id="sync-99999999").status_code == 200


def test_audit_counts_only(w):
    w.upload([c("1", "SecretPerson", "0412345678"), c("2", "B")])
    ents = [e for e in w.ns.services.audit.list(action="contacts.sync")]
    assert len(ents) == 1 and ents[0]["detail"] == "contacts=2 removed=0" and ents[0]["target_id"] == w.dev.device_id
    assert "SecretPerson" not in json.dumps(ents) and "412345678" not in json.dumps(ents)


# ---- snapshot swap ----
def test_partial_sync_without_final_deletes_nothing(w):
    w.upload([c("1", "A", N1), c("2", "B", N2), c("3", "C", N3)], sync_id="sync-AAAAAAAA")
    w.upload([c("1", "A2", N1)], sync_id="sync-BBBBBBBB", seq=0, final=False)
    assert names(w) == ["A2", "B", "C"]                            # B, C of the old snapshot are still there
    assert w.get("/api/v1/contacts").json["synced"][w.dev.device_id]["count"] == 3


def test_final_deletes_rows_missing_from_the_snapshot(w):
    w.upload([c("1", "A", N1), c("2", "B", N2), c("3", "C", N3)], sync_id="sync-AAAAAAAA")
    w.upload([c("1", "A", N1)], sync_id="sync-BBBBBBBB", seq=0, final=False)
    r = w.upload([c("3", "C", N3)], sync_id="sync-BBBBBBBB", seq=1, final=True)
    assert r.status_code == 200 and r.json["page_seq"] == 1
    assert names(w) == ["A", "C"]
    assert w.get("/api/v1/contacts").json["synced"][w.dev.device_id]["count"] == 2
    assert "contacts=2 removed=1" in [e["detail"] for e in w.ns.services.audit.list(action="contacts.sync")]


def test_resending_a_page_is_idempotent(w):
    pg = [c("1", "A", "0412345678"), c("2", "B", "0412345679")]
    assert w.upload(pg, final=False).status_code == 200
    ids = sorted(r.id for r in raw_rows(w))
    assert w.upload(pg, final=False).status_code == 200
    assert sorted(r.id for r in raw_rows(w)) == ids               # same rows, same ids (aad stable)
    assert w.upload(pg, seq=1).status_code == 200
    assert w.upload(pg, seq=1).status_code == 200                 # a re-sent final changes nothing
    assert names(w) == ["A", "B"] and len(raw_rows(w)) == 2
    assert all(listed(w)["contacts"])                              # still decryptable after updates


def test_update_changes_data_keeps_row(w):
    w.upload([c("1", "Old Name", "0412345678")], sync_id="sync-AAAAAAAA")
    rid = raw_rows(w)[0].id
    w.upload([c("1", "New Name", "0412345679")], sync_id="sync-BBBBBBBB")
    assert raw_rows(w)[0].id == rid and names(w) == ["New Name"]


def test_interleaved_sync_ids_newer_supersedes_and_stale_pages_are_refused(w):
    w.upload([c("0", "Base", N3)], sync_id="sync-00000000")
    w.upload([c("1", "A1", N1)], sync_id="sync-AAAAAAAA", seq=0, final=False)
    w.upload([c("2", "B1", N2)], sync_id="sync-BBBBBBBB", seq=0, final=False)       # supersedes A
    r = w.upload([c("3", "A2", N3)], sync_id="sync-AAAAAAAA", seq=1, final=True)    # stale: must not swap
    assert r.status_code == 409 and r.json["error"] == "sync_superseded"
    assert names(w) == ["A1", "B1", "Base"]                       # nothing was deleted by the stale final
    r = w.upload([c("4", "B2", N4)], sync_id="sync-BBBBBBBB", seq=1, final=True)
    assert r.status_code == 200
    assert names(w) == ["B1", "B2"]                                # A's leftovers and Base are gone


def test_later_page_without_a_started_sync_is_refused(w):
    r = w.upload([c("1", "A")], sync_id="sync-AAAAAAAA", seq=3, final=True)
    assert r.status_code == 409 and r.json["error"] == "sync_superseded"
    assert raw_rows(w) == []


def test_empty_final_snapshot_clears_everything(w):
    w.upload(SAMPLE, sync_id="sync-AAAAAAAA")
    assert w.upload([], sync_id="sync-BBBBBBBB").status_code == 200
    assert raw_rows(w) == []
    assert w.get("/api/v1/contacts").json["synced"][w.dev.device_id]["count"] == 0


def test_two_devices_are_independent_snapshots(w):
    d2 = w.more_device()
    w.upload([c("1", "OnPixel", "0412345678")])
    w.upload([c("1", "OnTablet", "0412345679")], dev=d2)         # same source id, other device
    assert names(w) == ["OnPixel", "OnTablet"]
    w.upload([], sync_id="sync-BBBBBBBB")
    assert names(w) == ["OnTablet"]
