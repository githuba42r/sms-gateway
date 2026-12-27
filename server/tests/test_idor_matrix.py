"""Task 39 security sweep: cross-account IDOR matrix.

Alice (the attacker: session AND an unrestricted read+send API token, AND her own paired phone) hits every user/device
route that takes an object id, with the ids of Bob's device, job, webhook, token, pairing code and message/contacts.
Every call must answer 403/404/409/422 (never 2xx with Bob's data), no reply may contain any of Bob's data, and Bob's
objects must be untouched afterwards. The route list is checked against the app's url map so a new id-taking route
cannot be added without a row here."""
import json
import re

import pytest

from contacts.conftest import World, c, page
from smsgw.db.repos import GoogleLink

BOB_TEXT = "BOB-SECRET-TEXT-4711"
BOB_TO = "+61400777888"
BOB_CONTACT = "Bobs Secret Contact"
BOB_JPEG = b"\xff\xd8\xff\xe0BOB-SECRET-PIXELS-0815" + b"\x00" * 64


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    bob_cl, bob_csrf, bob_dev = w.other_user("bob")
    w.bob_cl, w.bob_csrf, w.bob_dev = bob_cl, bob_csrf, bob_dev
    w.bob = w.ns.repos.accounts.by_username("bob")
    r = bob_cl.post("/api/v1/messages", headers=bob_csrf, json={"to": BOB_TO, "text": BOB_TEXT})
    assert r.status_code == 202, r.json
    w.bob_job = r.json["jobs"][0]["id"]
    r = bob_cl.post("/api/v1/webhooks", headers=bob_csrf,
                    json={"url": "https://hooks.example.com/bob", "events": ["message.received"]})
    assert r.status_code == 201, r.json
    w.bob_hook = r.json["id"]
    r = bob_cl.post("/api/v1/tokens", headers=bob_csrf, json={"scopes": ["read"], "label": "bobtok"})
    w.bob_token_id, w.bob_token = r.json["id"], r.json["token"]
    w.bob_pairing = bob_cl.post("/api/v1/devices/pair", headers=bob_csrf).json["pairing_id"]
    r = bob_cl.post("/api/v1/contacts", headers=bob_csrf, json={"name": "Bob Web", "numbers": [{"number": "+61400999111"}], "device_id": None})
    assert r.status_code == 201, r.json
    w.bob_contact = r.json["contact"]["id"]
    assert bob_dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": "b1", "direction": "in", "address": BOB_TO, "body": BOB_TEXT, "sim_subscription_id": 1,
         "ts_ms": int(w.clock.t * 1000)}]}).status_code == 200
    assert w.upload([c("1", BOB_CONTACT, "0400 777 888")], dev=bob_dev).status_code == 200
    w.bob_msg = w.ns.repos.messages.get_by_device_msg(w.bob_dev.device_id, "b1").id
    # MMS: Bob's staged upload, his sent MMS job's attachment and a part of his received MMS
    assert bob_dev.post("/api/v1/device/heartbeat", {"caps": ["mms_recv", "mms_send"]}).status_code == 200
    up = lambda: bob_cl.post("/api/v1/attachments", data=BOB_JPEG, headers=dict(bob_csrf, **{"Content-Type": "image/jpeg"}))
    w.bob_staged, w.bob_sent_att = up().json["id"], up().json["id"]
    r = bob_cl.post("/api/v1/messages", headers=bob_csrf, json={"to": BOB_TO, "text": "", "attachments": [w.bob_sent_att]})
    assert r.status_code == 202, r.json
    w.bob_mms_job = r.json["jobs"][0]["id"]
    assert bob_dev.post("/api/v1/device/messages", {"messages": [
        {"device_msg_id": "bm1", "direction": "in", "address": BOB_TO, "body": BOB_TEXT, "sim_subscription_id": 1,
         "ts_ms": 5, "kind": "mms", "parts": [{"ordinal": 0, "content_type": "image/jpeg", "size": len(BOB_JPEG)}]}]}
                         ).status_code == 200
    w.alice_tok = w.token(["read", "send"])
    w.bob_link = "b" * 32                                                  # Bob's linked Google account
    assert w.ns.repos.google_links.add(GoogleLink(id=w.bob_link, account_id=w.bob.id, uid="bob-google-uid", via="profile",
                                                  linked_ts=1), limit=5) == "ok"
    return w


def _calls(w):
    d, j, h, t, p = w.bob_dev.device_id, w.bob_job, w.bob_hook, w.bob_token_id, w.bob_pairing
    return [
        ("DELETE", f"/api/v1/messages/{j}", {"confirm": "delete"}, "/api/v1/messages/<entry_id>"),
        ("DELETE", f"/api/v1/messages/{w.bob_msg}", {"confirm": "delete"}, "/api/v1/messages/<entry_id>"),
        ("PUT", f"/api/v1/messages/{j}/star", None, "/api/v1/messages/<entry_id>/star"),
        ("PUT", f"/api/v1/messages/{w.bob_msg}/star", None, "/api/v1/messages/<entry_id>/star"),
        ("DELETE", f"/api/v1/messages/{w.bob_msg}/star", None, "/api/v1/messages/<entry_id>/star"),
        ("GET", f"/api/v1/messages/{j}", None, "/api/v1/messages/<job_id>"),
        ("POST", f"/api/v1/devices/{d}/resync", {}, "/api/v1/devices/<device_id>/resync"),
        ("POST", f"/api/v1/devices/{d}/probe", {}, "/api/v1/devices/<device_id>/probe"),
        ("PATCH", f"/api/v1/devices/{d}", {"name": "pwned"}, "/api/v1/devices/<device_id>"),
        ("PATCH", f"/api/v1/devices/{d}", {"default": True}, "/api/v1/devices/<device_id>"),
        ("DELETE", f"/api/v1/devices/{d}", {"confirm": "remove"}, "/api/v1/devices/<device_id>"),
        ("PATCH", f"/api/v1/webhooks/{h}", {"enabled": False}, "/api/v1/webhooks/<webhook_id>"),
        ("DELETE", f"/api/v1/webhooks/{h}", None, "/api/v1/webhooks/<webhook_id>"),
        ("GET", f"/api/v1/webhooks/{h}/deliveries", None, "/api/v1/webhooks/<webhook_id>/deliveries"),
        ("POST", f"/api/v1/webhooks/{h}/test", {}, "/api/v1/webhooks/<webhook_id>/test"),
        ("DELETE", f"/api/v1/tokens/{t}", None, "/api/v1/tokens/<token_id>"),
        ("POST", f"/api/v1/devices/{d}/contacts/sync", {}, "/api/v1/devices/<device_id>/contacts/sync"),
        ("DELETE", f"/api/v1/devices/{d}/contacts", {"confirm": "forget"}, "/api/v1/devices/<device_id>/contacts"),
        ("DELETE", f"/api/v1/devices/{d}/alerts/number_conflict", {}, "/api/v1/devices/<device_id>/alerts/<kind>"),
        ("GET", f"/api/v1/pairing/{p}", None, "/api/v1/pairing/<pairing_id>"),
        ("PUT", f"/api/v1/contacts/{w.bob_contact}", {"name": "pwned", "numbers": [{"number": "+61400999222"}]}, "/api/v1/contacts/<contact_id>"),
        ("DELETE", f"/api/v1/contacts/{w.bob_contact}", {"confirm": "delete"}, "/api/v1/contacts/<contact_id>"),
        ("GET", f"/api/v1/attachments/{w.bob_staged}", None, "/api/v1/attachments/<id>"),
        ("GET", f"/api/v1/attachments/{w.bob_sent_att}?thumb=1", None, "/api/v1/attachments/<id>"),
        ("GET", f"/api/v1/attachments/{w.bob_sent_att}", None, "/api/v1/attachments/<id>"),
        ("DELETE", f"/api/v1/attachments/{w.bob_staged}", None, "/api/v1/attachments/<id>"),
        ("POST", f"/api/v1/attachments?thumb_of={w.bob_staged}", None, None),
        ("POST", "/api/v1/messages", {"to": "+61400111222", "text": "", "attachments": [w.bob_staged]}, None),
        ("DELETE", f"/api/v1/account/google/{w.bob_link}", None, "/api/v1/account/google/<link_id>"),
        # ids inside bodies / query strings
        ("PUT", "/api/v1/account/default-device", {"device_id": d}, None),
        ("POST", "/api/v1/messages", {"to": "+61400111222", "text": "x", "device_id": d}, None),
        ("POST", "/api/v1/webhooks", {"url": "https://hooks.example.com/a", "events": ["message.received"],
                                      "device_id": d}, None),
        ("POST", "/api/v1/tokens", {"scopes": ["read"], "device_id": d}, None),
        ("GET", f"/api/v1/contacts?device_id={d}", None, None),
    ]


# routes that take an id but are NOT user-owned-object routes (covered elsewhere): admin console (role matrix in
# tests/admin/test_roles.py), public token pages, the device's own job report (tested below)
_OTHER = re.compile(r"^/(api/v1/admin/|invite/|totp/recover/|verify-email/|password-reset/|approve/|admin/|conversation/)")


def test_matrix_covers_every_id_route(world):
    covered = {x[3] for x in _calls(world) if x[3]} | {"/api/v1/device/jobs/<job_id>/report",
                                                       "/api/v1/device/jobs/<job_id>/attachments/<attachment_id>",
                                                       "/api/v1/device/messages/<device_msg_id>/parts/<int:ordinal>",
                                                       "/api/v1/device/messages/<device_msg_id>/parts/<int:ordinal>/missing"} | {
        # phone sign-in: the cross-account matrix for these is tests/phoneauth/test_idor.py
        "/api/v1/auth/phone/<request_id>/status", "/api/v1/auth/phone/<request_id>/resend",
        "/api/v1/auth/phone/<request_id>/cancel", "/api/v1/auth/phone/<request_id>/complete",
        "/api/v1/device/auth/<request_id>", "/api/v1/device/auth/<request_id>/decision",
        # the extension's phone grant: tests/oauth/test_phone_grant.py::test_alice_cannot_touch_bobs_extension_request
        "/oauth/phone/<request_id>/status", "/oauth/phone/<request_id>/cancel", "/oauth/phone/<request_id>/complete"}
    rules = {r.rule for r in world.app.url_map.iter_rules() if "<" in r.rule and not _OTHER.match(r.rule)
             and not r.rule.startswith("/static")}
    assert rules - covered == set(), "add these routes to the IDOR matrix"


@pytest.mark.parametrize("via", ["session", "token"])
def test_other_accounts_ids_are_refused_and_leak_nothing(world, via):
    w = world
    secrets_ = [BOB_TEXT, BOB_TO, "400777888", BOB_CONTACT, "bob-phone", "hooks.example.com/bob", w.bob_token,
                w.bob.username + "@", "bobtok", "BOB-SECRET-PIXELS"]
    for method, url, body, _ in _calls(w):
        headers = dict(w.alice_tok) if via == "token" else dict(w.csrf)   # session-only routes refuse a token (401)
        kw = {"headers": headers}
        if body is not None:
            kw["data"], headers["Content-Type"] = json.dumps(body), "application/json"
        r = w.client.open(url, method=method, **kw) if via == "session" else \
            w.app.test_client().open(url, method=method, **kw)
        text = r.get_data(as_text=True)
        if url.startswith("/api/v1/contacts?"):
            assert r.status_code in (403, 404), (method, url, r.status_code, text)
        else:
            assert r.status_code in (401, 403, 404, 409, 422), (via, method, url, r.status_code, text)
        for s in secrets_:
            assert s not in text, (via, method, url, s)
    # Bob's objects are untouched
    dev = w.ns.repos.devices.get(w.bob_dev.device_id)
    assert dev is not None and dev.status == "active" and dev.name == "bob-phone"
    assert w.ns.repos.webhooks.get(w.bob_hook).enabled is True
    assert w.ns.repos.tokens.get(w.bob_token_id).revoked is False
    assert w.ns.repos.jobs.get(w.bob_job).state == "queued"
    assert w.ns.repos.messages.get(w.bob_msg) is not None
    assert not w.ns.repos.messages.is_tombstoned(w.bob_dev.device_id, "b1")
    assert w.ns.repos.messages.starred_ids(w.bob.id) == set() and w.ns.repos.messages.starred_ids(w.acct.id) == set()
    assert w.ns.repos.contacts.count_for_device(w.bob_dev.device_id) == 1
    assert w.ns.repos.accounts.get(w.bob.id).default_device_id == w.bob_dev.device_id
    assert w.ns.repos.accounts.get(w.acct.id).default_device_id != w.bob_dev.device_id
    assert w.ns.repos.jobs.list_queued_for_device(w.dev.device_id) == []     # nothing was sent via Bob's phone
    assert w.ns.repos.attachments.get(w.bob_staged).state == "staged"       # Bob's upload is untouched, not consumed
    assert w.ns.repos.attachments.thumb_for(w.bob_staged) is None
    assert w.ns.repos.google_links.get(w.bob_link).account_id == w.bob.id


def test_list_endpoints_never_return_another_accounts_data(world):
    w = world
    for via in (w.csrf, w.alice_tok):
        cl = w.client if via is w.csrf else w.app.test_client()
        for url in ("/api/v1/messages", f"/api/v1/messages?device_id={w.bob_dev.device_id}",
                    f"/api/v1/messages?conversation={BOB_TO.replace('+', '%2B')}", "/api/v1/conversations",
                    "/api/v1/search?q=BOB", "/api/v1/devices", "/api/v1/webhooks", "/api/v1/contacts",
                    "/api/v1/contacts?q=Bobs"):
            r = cl.get(url, headers=via)
            assert r.status_code == 200, (url, r.status_code)
            text = r.get_data(as_text=True)
            for s in (BOB_TEXT, BOB_TO, BOB_CONTACT, "bob-phone", w.bob_dev.device_id, w.bob_hook, w.bob_job):
                assert s not in text, (url, s)
    text = w.client.get("/api/v1/tokens", headers=w.csrf).get_data(as_text=True)
    assert w.bob_token_id not in text and "bobtok" not in text


def test_a_device_cannot_reach_another_accounts_mms_bytes(world):
    w = world
    path = f"/api/v1/device/jobs/{w.bob_mms_job}/attachments/{w.bob_sent_att}"
    r = w.dev.get(path)
    assert r.status_code == 404 and b"BOB-SECRET" not in r.data
    w.bob_dev.post("/api/v1/device/jobs/pull", {})            # Bob's SMS job, then his MMS job
    w.bob_dev.post("/api/v1/device/jobs/pull", {})            # leased by Bob's phone: still nothing for Alice's
    assert w.dev.get(path).status_code == 404
    assert w.bob_dev.get(path).data == BOB_JPEG
    for sub in ("", "/missing"):
        p = "/api/v1/device/messages/bm1/parts/0" + sub
        r = w.dev.c.put(p, data=BOB_JPEG if not sub else b"", headers=w.dev.headers("PUT", p, BOB_JPEG if not sub else b""))
        assert r.status_code == 404, (p, r.status_code)
    m = w.ns.repos.messages.get_by_device_msg(w.bob_dev.device_id, "bm1")
    assert w.ns.repos.attachments.by_ordinal(m.id, 0).state == "pending"


def test_a_device_cannot_report_or_pull_another_accounts_job(world):
    w = world
    r = w.dev.post(f"/api/v1/device/jobs/{w.bob_job}/report", {"state": "sent"})
    assert r.status_code in (403, 404)
    assert BOB_TEXT not in r.get_data(as_text=True)
    r = w.dev.post("/api/v1/device/jobs/pull", {})
    assert r.status_code == 204                                   # Alice's phone never leases Bob's job
    assert w.ns.repos.jobs.get(w.bob_job).state == "queued"


def test_bobs_token_cannot_reach_alices_objects(world):
    w = world
    tok = {"Authorization": "Bearer " + w.bob_token}
    cl = w.app.test_client()
    assert cl.get(f"/api/v1/messages?device_id={w.dev.device_id}", headers=tok).json["messages"] == []
    assert cl.get("/api/v1/devices", headers=tok).json["devices"][0]["id"] == w.bob_dev.device_id
    assert cl.post(f"/api/v1/devices/{w.dev.device_id}/probe", headers=tok).status_code in (403, 404)
