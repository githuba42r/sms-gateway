"""Task 27: server-side enforcement of 'view + Reset with confirm' for both Firebase files."""
import json

import pytest

from e2e_helpers import user_session
from test_tokens_and_fcm import GOOD_SA, OPTS, PRIV, _no_file_env


def _audit(c):
    return c.get("/api/v1/admin/audit?limit=100").json["entries"]


def _full(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS}).status_code == 200
    return app, c, csrf


# ---- 409 already_configured ----
def test_service_account_put_when_one_is_stored_is_409_and_changes_nothing(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    ns = app.extensions["smsgw"]
    before = ns.repos.settings.get("fcm_service_account")
    other = {**GOOD_SA, "project_id": "proj-2"}
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": other})
    assert r.status_code == 409 and r.json["error"] == "already_configured"
    assert "Reset" in r.json["detail"]
    assert ns.repos.settings.get("fcm_service_account") == before
    assert PRIV not in r.get_data(as_text=True)


def test_client_options_put_when_all_four_saved_is_409(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": {**OPTS, "projectId": "proj-9"}})
    assert r.status_code == 409 and r.json["error"] == "already_configured" and "Reset" in r.json["detail"]
    assert c.get("/api/v1/admin/fcm").json["client_options"] == OPTS


def test_combined_put_with_one_already_configured_stores_neither(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS}).status_code == 200
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    assert r.status_code == 409
    assert c.get("/api/v1/admin/fcm").json["configured"] is False      # the key was not stored either


def test_partial_client_options_may_still_be_completed(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    ns.repos.settings.set("fcm_client_options", json.dumps({"projectId": "proj-1"}))      # fewer than four saved
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS}).status_code == 200


def test_adding_the_missing_half_is_still_allowed(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS}).status_code == 200
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200


def test_reinit_is_unchanged_when_configured(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    assert c.post("/api/v1/admin/fcm/reinit", headers=csrf).status_code == 200


# ---- confirmation_required ----
@pytest.mark.parametrize("path", ["/api/v1/admin/fcm", "/api/v1/admin/fcm/client-options"])
def test_reset_without_confirmation_is_422_and_deletes_nothing(tmp_path, clock, path):
    app, c, csrf = _full(tmp_path, clock)
    for kw in ({}, {"json": {}}, {"json": {"confirm": "yes"}}, {"json": {"confirm": True}}, {"query_string": {"confirm": "nope"}}):
        r = c.delete(path, headers=csrf, **kw)
        assert r.status_code == 422 and r.json["error"] == "confirmation_required", kw
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is True and j["client_options"] == OPTS


def test_reset_service_account_with_body_confirm_keeps_client_options(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    ns = app.extensions["smsgw"]
    r = c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"})
    assert r.status_code == 200 and r.json["configured"] is False and r.json["client_options"] == OPTS
    assert ns.repos.settings.get("fcm_service_account") is None and ns.fcm.get() is None
    assert ns.repos.settings.get("fcm_service_account_stored_ts") is None
    # and it may now be added again
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200


def test_reset_client_options_with_query_confirm_keeps_service_account(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    r = c.delete("/api/v1/admin/fcm/client-options?confirm=reset", headers=csrf)
    assert r.status_code == 200 and r.json["client_options"] is None and r.json["configured"] is True
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS}).status_code == 200


def test_keep_client_options_query_is_gone(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    r = c.delete("/api/v1/admin/fcm?keep_client_options=1&confirm=reset", headers=csrf)
    assert r.status_code == 200 and r.json["client_options"] == OPTS      # service-account reset never touches options


def test_reset_audit_entries_without_values(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"})
    c.delete("/api/v1/admin/fcm/client-options", headers=csrf, json={"confirm": "reset"})
    acts = [e["action"] for e in _audit(c)]
    assert acts.count("settings.fcm.reset") == 1 and acts.count("settings.fcm.client_options.reset") == 1
    assert "settings.fcm.delete" not in acts
    text = json.dumps(_audit(c))
    for secret in (PRIV, "proj-1", "FIXTURE-PUBLIC-KEY"):
        assert secret not in text


def test_refused_reset_is_not_audited_as_reset(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    c.delete("/api/v1/admin/fcm", headers=csrf)
    assert "settings.fcm.reset" not in [e["action"] for e in _audit(c)]


def test_reset_on_file_source_never_touches_the_file_config(env):
    _, c, csrf = env
    r = c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"})
    assert r.status_code == 409 and r.json["error"] == "file_sourced"
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is True and j["source"] == "file"


def test_reset_routes_need_csrf_and_admin(tmp_path, clock):
    app, c, csrf = _full(tmp_path, clock)
    uc = app.test_client()
    h = user_session(uc, "normal")
    for path in ("/api/v1/admin/fcm", "/api/v1/admin/fcm/client-options"):
        assert c.delete(path, json={"confirm": "reset"}).status_code == 403             # csrf
        assert app.test_client().delete(path, json={"confirm": "reset"}).status_code in (401, 403)
        assert uc.delete(path, headers=h, json={"confirm": "reset"}).status_code == 403
    assert c.get("/api/v1/admin/fcm").json["configured"] is True
