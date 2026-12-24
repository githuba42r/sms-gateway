"""Device gate matrix, doorbell ring, forget flow, cascades, and the admin-never-sees-contacts guarantees."""
import json

import pytest
from sqlalchemy import select

from smsgw.crypto.doorbell import open_doorbell
from smsgw.db import schema as sch

from .conftest import World, c, page

SECRET_NAME, SECRET_NUMBER = "Zebediah Quillfeather", "0412345678"
PLANT = [c("1", SECRET_NAME, SECRET_NUMBER)]


def n_rows(w):
    with w.ns.engine.connect() as conn:
        return (len(conn.execute(select(sch.contacts)).all()), len(conn.execute(select(sch.contact_syncs)).all()))


# ---- device gate ----
@pytest.mark.parametrize("status", ["revoked", "unregistered", "disabled", "pending", "blocked"])
def test_non_active_device_is_refused_with_401(w, status):
    w.ns.repos.devices.update_status(w.dev.device_id, status)
    r = w.upload(PLANT)
    # Task 43: a revoked device gets its own code; every other status keeps the generic message
    want = {"error": "device_revoked"} if status == "revoked" else {"error": "device authentication failed"}
    assert r.status_code == 401 and r.json == want
    assert n_rows(w) == (0, 0)


@pytest.mark.parametrize("status", ["disabled", "rejected", "pending", "invited", "unverified"])
def test_non_active_owner_is_refused(w, status):
    w.ns.repos.accounts.set_status(w.acct.id, status)
    assert w.upload(PLANT).status_code == 401
    w.ns.repos.accounts.set_status(w.acct.id, "active")
    assert w.upload(PLANT).status_code == 200


def test_bad_signature_and_anonymous_are_401(w):
    assert w.app.test_client().post("/api/v1/device/contacts", json=page(PLANT)).status_code == 401
    body = json.dumps(page(PLANT)).encode()
    h = w.dev.headers("POST", "/api/v1/device/contacts", body)
    h["X-Device-Signature"] = w.dev.headers("POST", "/api/v1/device/contacts", b"other")["X-Device-Signature"]
    assert w.dev.c.post("/api/v1/device/contacts", data=body, headers=h).status_code == 401


# ---- ring ----
def ring(w, dev=None, **kw):
    return w.client.post(f"/api/v1/devices/{(dev or w.dev).device_id}/contacts/sync", headers=w.csrf, **kw)


def test_ring_sends_a_sealed_contacts_doorbell(w):
    r = ring(w)
    assert r.status_code == 202 and r.json == {"status": "ringing"}
    msg = open_doorbell(w.dev.push_key, w.fcm.data())
    assert msg["type"] == "contacts" and msg["v"] == 1 and msg["server_url"] == "https://sms.example.com"
    assert set(msg) == {"v", "type", "server_url", "push_id", "challenge_key"}     # plaintext otherwise unchanged
    assert msg["push_id"].startswith("contacts-")


def test_ring_503_when_fcm_unconfigured(tmp_path):
    w = World(tmp_path, settings={"fcm_service_account": None})
    assert ring(w).status_code == 503 and ring(w).json["error"] == "push_unavailable"


def test_ring_409_for_unpushable_device(w):
    w.ns.repos.devices.update_fcm_token(w.dev.device_id, None)
    r = ring(w)
    assert r.status_code == 409 and r.json["error"] == "device_not_pushable"


def test_ring_rate_limit_6_per_hour_per_device(w):
    for _ in range(6):
        assert ring(w).status_code == 202
    r = ring(w)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    d2 = w.more_device()
    assert ring(w, d2).status_code == 202


def test_ring_other_users_device_404_and_token_scopes(w):
    cl, csrf, bdev = w.other_user()
    assert ring(w, bdev).status_code == 404
    t = w.app.test_client()
    assert t.post(f"/api/v1/devices/{w.dev.device_id}/contacts/sync", headers=w.token(["read"])).status_code == 403
    assert t.post(f"/api/v1/devices/{w.dev.device_id}/contacts/sync", headers=w.token(["send"])).status_code == 202


def test_ring_requires_csrf_for_sessions(w):
    assert w.client.post(f"/api/v1/devices/{w.dev.device_id}/contacts/sync").status_code == 403


# ---- forget ----
def test_forget_requires_confirmation_then_deletes_one_device(w):
    d2 = w.more_device()
    w.upload(PLANT)
    w.upload([c("1", "Other", "0412345679")], dev=d2)
    url = f"/api/v1/devices/{w.dev.device_id}/contacts"
    r = w.client.delete(url, headers=w.csrf)
    assert r.status_code == 422 and r.json["error"] == "confirmation_required"
    assert w.client.delete(url, headers=w.csrf, json={"confirm": "yes"}).status_code == 422
    assert n_rows(w) == (2, 2)
    r = w.client.delete(url, headers=w.csrf, json={"confirm": "forget"})
    assert r.status_code == 200 and r.json == {"ok": True, "deleted": 1}
    assert n_rows(w) == (1, 1)
    ent = w.ns.services.audit.list(action="contacts.forget")
    assert len(ent) == 1 and ent[0]["detail"] == "devices=1 contacts=1" and SECRET_NAME not in json.dumps(ent)


def test_forget_all_devices_and_query_confirm(w):
    d2 = w.more_device()
    w.upload(PLANT)
    w.upload([c("1", "Other", "0412345679")], dev=d2)
    r = w.client.delete("/api/v1/contacts", headers=w.csrf)
    assert r.status_code == 422
    r = w.client.delete("/api/v1/contacts?confirm=forget", headers=w.csrf)
    assert r.status_code == 200 and r.json["deleted"] == 2 and r.json["devices"] == 2
    assert n_rows(w) == (0, 0)
    assert w.get("/api/v1/contacts").json == {"contacts": [], "synced": {}, "next_cursor": None}


def test_forget_needs_csrf_session_only_and_owner(w):
    w.upload(PLANT)
    assert w.client.delete("/api/v1/contacts", json={"confirm": "forget"}).status_code == 403     # no CSRF
    t = w.app.test_client()
    h = w.token(["read", "send"])
    assert t.delete("/api/v1/contacts", headers=h, json={"confirm": "forget"}).status_code == 401  # tokens may not
    cl, csrf, bdev = w.other_user()
    r = cl.delete(f"/api/v1/devices/{w.dev.device_id}/contacts", headers=csrf, json={"confirm": "forget"})
    assert r.status_code == 404
    assert cl.delete("/api/v1/contacts", headers=csrf, json={"confirm": "forget"}).status_code == 200
    assert n_rows(w) == (1, 1)                    # bob forgetting his own (nothing) leaves alice's untouched


def test_after_forget_a_device_can_sync_again(w):
    w.upload(PLANT, final=False)
    w.client.delete("/api/v1/contacts", headers=w.csrf, json={"confirm": "forget"})
    assert w.upload(PLANT, seq=1).status_code == 409              # mid-sync pages after a forget are refused
    assert w.upload(PLANT, sync_id="sync-NEWNEWNEW").status_code == 200


# ---- cascades ----
def test_unpair_deletes_contacts(w):
    d2 = w.more_device()
    w.upload(PLANT)
    w.upload([c("1", "Keep", "0412345679")], dev=d2)
    assert w.client.delete(f"/api/v1/devices/{w.dev.device_id}", headers=w.csrf, json={"confirm": "remove"}).status_code == 200
    assert n_rows(w) == (1, 1)


def test_admin_remove_device_deletes_contacts(w):
    w.upload(PLANT)
    r = w.admin.delete(f"/api/v1/admin/devices/{w.dev.device_id}", headers=w.acsrf, json={"confirm": "Pixel"})
    assert r.status_code == 200 and n_rows(w) == (0, 0)


def test_device_row_delete_cascades(w):
    w.upload(PLANT)
    w.ns.repos.devices.delete(w.dev.device_id)
    assert n_rows(w) == (0, 0)


def test_admin_delete_user_deletes_contacts(w):
    w.upload(PLANT)
    r = w.admin.delete(f"/api/v1/admin/users/{w.acct.id}", headers=w.acsrf, json={"confirm": "alice"})
    assert r.status_code == 200 and n_rows(w) == (0, 0)


# ---- admins never see contacts ----
USER_ROUTES = [("GET", "/api/v1/contacts"), ("GET", "/api/v1/contacts?q=zeb"), ("DELETE", "/api/v1/contacts"),
               ("POST", "/api/v1/devices/{d}/contacts/sync"), ("DELETE", "/api/v1/devices/{d}/contacts")]


@pytest.mark.parametrize("method,path", USER_ROUTES)
def test_admin_gets_403_on_every_contacts_route(w, method, path):
    w.upload(PLANT)
    r = w.admin.open(path.format(d=w.dev.device_id), method=method, headers=w.acsrf, json={"confirm": "forget"})
    assert r.status_code == 403 and r.json["error"] == "admin_cannot_use_user_features"
    assert n_rows(w) == (1, 1)


def test_admin_api_token_is_also_refused(w):
    admin = w.ns.repos.accounts.by_username("boss")
    raw, _ = w.ns.services.tokens.issue_token_ex(admin.id, {"send", "read"}, None, "old")
    r = w.app.test_client().get("/api/v1/contacts", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 403


def test_no_admin_payload_contains_contact_data(w):
    w.upload(PLANT + [c("2", "Other Person", "0498765432")])
    assert ring(w).status_code == 202
    pages = ["/api/v1/admin/overview", "/api/v1/admin/users", f"/api/v1/admin/users/{w.acct.id}",
             "/api/v1/admin/setup-status", "/api/v1/admin/audit?limit=500", "/api/v1/admin/accounts",
             "/admin/users", f"/admin/users/{w.acct.id}", "/admin/audit", "/admin/settings", "/admin"]
    needles = [SECRET_NAME, "Quillfeather", "Other Person", SECRET_NUMBER, "412345678", "498765432"]
    seen_audit = False
    for p in pages:
        r = w.admin.get(p)
        text = r.get_data(as_text=True)
        for n in needles:
            assert n not in text, (p, n)
        if p.startswith("/api/v1/admin/audit"):
            seen_audit = "contacts.sync" in text            # counts-only audit entries are fine
    assert seen_audit


def test_admin_pages_have_no_contacts_ui(w):
    for p in ("/admin/users", f"/admin/users/{w.acct.id}", "/admin/audit", "/admin/settings"):
        html = w.admin.get(p).get_data(as_text=True)
        assert "contactsmodel" not in html and "recipient" not in html.lower(), p
