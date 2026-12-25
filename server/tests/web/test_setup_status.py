"""Task 27: GET /api/v1/admin/setup-status reports REAL setup state and never any secret."""
import json

import pytest

from e2e_helpers import user_session
from test_tokens_and_fcm import GOOD_SA, OPTS, PRIV, _no_file_env

WEB = {"apiKey": "FIXTURE-WEB-KEY-0000", "authDomain": "example-project-0000.firebaseapp.com",
       "appId": "1:000000000000:web:0000", "projectId": "example-project-0000"}


def _items(c):
    r = c.get("/api/v1/admin/setup-status")
    assert r.status_code == 200, r.json
    return {i["id"]: i for i in r.json["items"]}, r


def test_shape_and_static_facts(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    items, r = _items(c)
    assert set(items) == {"admin", "push", "email", "authentication", "phone_signin", "local-signin"}
    for i in items.values():
        assert set(i) == {"id", "title", "kind", "state", "detail", "href"}
        assert i["kind"] in ("required", "optional", "info") and i["state"] in ("complete", "todo")
        assert i["href"].startswith("/admin/") and i["title"] and i["detail"]
    assert items["push"]["kind"] == "required" and items["email"]["kind"] == "required"
    assert items["authentication"]["kind"] == "optional"
    assert items["admin"]["state"] == "complete" and items["local-signin"]["state"] == "complete"
    assert items["local-signin"]["kind"] == "info" and items["admin"]["kind"] == "info"
    assert "audit" not in items


def test_push_states(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    items, _ = _items(c)
    assert items["push"]["state"] == "todo" and "service-account" in items["push"]["detail"] and "client options" in items["push"]["detail"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    items, _ = _items(c)
    assert items["push"]["state"] == "todo" and "service-account key" in items["push"]["detail"]
    assert "client options" not in items["push"]["detail"].replace("client options saved", "")
    c.delete("/api/v1/admin/fcm/client-options", headers=csrf, json={"confirm": "reset"})
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    items, _ = _items(c)
    assert items["push"]["state"] == "todo" and "client options" in items["push"]["detail"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    items, _ = _items(c)
    assert items["push"]["state"] == "complete"


def test_push_partial_client_options_do_not_count(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    ns.repos.settings.set("fcm_client_options", json.dumps({"projectId": "proj-1", "apiKey": "K"}))
    items, _ = _items(c)
    assert items["push"]["state"] == "todo"


def test_push_file_sourced_service_account_counts(env):
    _, c, csrf = env              # fixture env: key comes from a file
    items, _ = _items(c)
    assert items["push"]["state"] == "todo" and "client options" in items["push"]["detail"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    items, _ = _items(c)
    assert items["push"]["state"] == "complete"


def test_push_failed_check_is_todo(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    ns.fcm.record_check(False, int(clock()), "Google rejected the key")
    items, _ = _items(c)
    assert items["push"]["state"] == "todo" and "did not accept" in items["push"]["detail"]


def test_email_states(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    items, _ = _items(c)
    assert items["email"]["state"] == "todo" and "Required" in items["email"]["detail"]
    assert c.put("/api/v1/admin/email", headers=csrf, json={"host": "smtp.example.com", "from": "x@example.com",
                 "password": "SMTP-PASSWORD-123", "security": "starttls"}).status_code == 200
    items, r = _items(c)
    assert items["email"]["state"] == "complete"
    assert "SMTP-PASSWORD-123" not in r.get_data(as_text=True) and "smtp.example.com" not in r.get_data(as_text=True)
    c.delete("/api/v1/admin/email", headers=csrf)
    assert _items(c)[0]["email"]["state"] == "todo"


def test_email_from_environment_counts(tmp_path, clock):
    from e2e_helpers import admin_session, make_app
    app, *_ = make_app(tmp_path, clock, settings={"smtp_host": "relay.example.net", "smtp_from": "g@example.net",
                                                  "smtp_security": "none"})
    c = app.test_client()
    admin_session(c)
    assert _items(c)[0]["email"]["state"] == "complete"


def test_authentication_states(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    items, _ = _items(c)
    assert items["authentication"]["state"] == "todo" and items["authentication"]["kind"] == "optional"
    assert c.put("/api/v1/admin/auth", headers=csrf, json={"project_id": "example-project-0000", "web_config": WEB}
                 ).status_code == 200
    items, _ = _items(c)
    assert items["authentication"]["state"] == "todo"          # configured but not switched on
    assert c.put("/api/v1/admin/auth", headers=csrf, json={"firebase_enabled": True}).status_code == 200
    items, r = _items(c)
    assert items["authentication"]["state"] == "complete"
    assert WEB["apiKey"] not in r.get_data(as_text=True)
    assert c.put("/api/v1/admin/auth", headers=csrf, json={"firebase_enabled": False}).status_code == 200
    assert _items(c)[0]["authentication"]["state"] == "todo"


def test_no_secrets_anywhere_in_the_payload(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    c.put("/api/v1/admin/email", headers=csrf, json={"host": "smtp.example.com", "from": "x@example.com",
          "password": "SMTP-PASSWORD-123", "security": "starttls"})
    text = c.get("/api/v1/admin/setup-status").get_data(as_text=True)
    for secret in (PRIV, "svc@proj-1", "FIXTURE-PUBLIC-KEY", "SMTP-PASSWORD-123", "boss", "proj-1"):
        assert secret not in text, secret


def test_admin_only_and_session_only(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert app.test_client().get("/api/v1/admin/setup-status").status_code == 401
    uc = app.test_client()
    user_session(uc, "normal")
    assert uc.get("/api/v1/admin/setup-status").status_code == 403
