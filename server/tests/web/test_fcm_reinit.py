import json
import time

import pytest

from e2e_helpers import admin_session, make_app, user_session
from test_tokens_and_fcm import GOOD_SA, OPTS, PRIV, _no_file_env


def _audit(c):
    return c.get("/api/v1/admin/audit?limit=50").json["entries"]


def test_get_reports_stored_ts_and_source(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is False and j["stored_ts"] is None and j["source"] is None
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is True and j["source"] == "db" and j["stored_ts"] == int(clock())
    text = json.dumps(j)
    assert PRIV not in text and "client_email" not in text and "svc@" not in text and "private_key" not in text


def test_file_source_has_no_stored_ts(env):
    _, c, _ = env
    j = c.get("/api/v1/admin/fcm").json
    assert j["source"] == "file" and j["stored_ts"] is None


def test_reinit_success_mints_token_again_and_audits(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    mints = []
    ns.fcm.set_token_source_factory(lambda info: (lambda: mints.append(1) or "tok"))
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert r.status_code == 200, r.json
    assert r.json["ok"] is True and r.json["project_id"] == "proj-1" and isinstance(r.json["checked_ts"], int)
    assert len(mints) == 1
    assert PRIV not in r.get_data(as_text=True)
    ent = [e for e in _audit(c) if e["action"] == "settings.fcm.reinit"]
    assert len(ent) == 1 and "proj-1" not in json.dumps(ent) and PRIV not in json.dumps(ent)


def test_reinit_works_for_file_source(env):
    _, c, csrf = env
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert r.status_code == 200 and r.json["project_id"] == "proj-1"


def test_reinit_not_configured(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert r.status_code == 422 and r.json["ok"] is False and r.json["error"] == "not_configured"


def test_reinit_token_failure_is_readable_and_secret_free(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})

    def bad(info):
        def src():
            raise RuntimeError("boom " + PRIV)
        return src
    ns.fcm.set_token_source_factory(bad)
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert r.status_code == 422 and r.json["ok"] is False and r.json["error"]
    assert PRIV not in r.get_data(as_text=True)


def test_reinit_times_out_with_504(tmp_path, clock, monkeypatch):
    from smsgw.api import v1_account
    monkeypatch.setattr(v1_account, "VALIDATE_TIMEOUT_S", 0.2)
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    ns.fcm.set_token_source_factory(lambda info: (lambda: time.sleep(2) or "tok"))
    t = time.time()
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert time.time() - t < 1.5
    assert r.status_code == 504 and r.json["ok"] is False and r.json["error"] == "network_timeout"


def test_put_validation_times_out_with_504_and_stores_nothing(tmp_path, clock, monkeypatch):
    from smsgw.api import v1_account
    monkeypatch.setattr(v1_account, "VALIDATE_TIMEOUT_S", 0.2)
    from smsgw.app import create_app
    from e2e_helpers import FakeFcm, FakeHook, make_settings, resolver
    app = create_app(make_settings(tmp_path, fcm_service_account=None), fcm_transport=FakeFcm(), clock=clock,
                     fcm_token_source_factory=lambda info: (lambda: time.sleep(2) or "tok"),
                     webhook_transport=FakeHook(), webhook_resolver=resolver, pbkdf2_iterations=1000)
    c = app.test_client()
    csrf = admin_session(c)
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert r.status_code == 504 and r.json["error"] == "network_timeout"
    assert app.extensions["smsgw"].repos.settings.get("fcm_service_account") is None


def test_reinit_auth_csrf_and_admin_only(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.post("/api/v1/admin/fcm/reinit").status_code == 403                    # no csrf
    assert app.test_client().post("/api/v1/admin/fcm/reinit").status_code in (401, 403)
    uc = app.test_client()
    ucsrf = user_session(uc, "normal")
    assert uc.post("/api/v1/admin/fcm/reinit", headers=ucsrf).status_code == 403


def test_reinit_rate_limited(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    codes = [c.post("/api/v1/admin/fcm/reinit", headers=csrf).status_code for _ in range(12)]
    assert 429 in codes


def test_reset_keep_client_options(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    r = c.delete("/api/v1/admin/fcm?keep_client_options=1", headers=csrf)
    assert r.status_code == 200 and r.json["configured"] is False and r.json["client_options"] == OPTS
    assert ns.repos.settings.get("fcm_service_account") is None
    assert ns.repos.settings.get("fcm_service_account_stored_ts") is None
    assert c.get("/api/v1/admin/fcm").json["stored_ts"] is None


def test_reset_default_clears_options_and_audits_without_values(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS})
    r = c.delete("/api/v1/admin/fcm", headers=csrf)
    assert r.json["client_options"] is None
    ent = [e for e in _audit(c) if e["action"] == "settings.fcm.delete"]
    assert len(ent) == 1
    text = json.dumps(ent)
    assert PRIV not in text and "proj-1" not in text and "FIXTURE-PUBLIC-KEY" not in text


def test_reset_on_file_source_keeps_file_config(env):
    _, c, csrf = env
    r = c.delete("/api/v1/admin/fcm", headers=csrf)
    assert r.json["configured"] is True and r.json["source"] == "file"


def test_bad_key_message_is_specific(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": {**GOOD_SA, "project_id": ""}})
    assert r.status_code == 422 and "project_id" in r.json["detail"]


# ---------------- Task 26: last_check, project ids, rate limit, timeouts, wording ----------------
def _failing(info):
    def src():
        raise RuntimeError("boom " + PRIV)
    return src


def test_failed_reinit_is_remembered_in_get_and_success_clears_it(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert c.get("/api/v1/admin/fcm").json["last_check"] == {"ok": True, "ts": int(clock())}
    ns.fcm.set_token_source_factory(_failing)
    r = c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert r.status_code == 422
    j = c.get("/api/v1/admin/fcm").json
    lc = j["last_check"]
    assert lc["ok"] is False and lc["error"] and isinstance(lc["ts"], int)
    assert PRIV not in json.dumps(j)
    ns.fcm.set_token_source_factory(lambda info: (lambda: "tok"))
    assert c.post("/api/v1/admin/fcm/reinit", headers=csrf).status_code == 200
    j = c.get("/api/v1/admin/fcm").json
    assert j["last_check"]["ok"] is True and "error" not in j["last_check"]


def test_last_check_is_cleared_by_a_new_put_and_by_reset(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    ns.fcm.set_token_source_factory(_failing)
    c.post("/api/v1/admin/fcm/reinit", headers=csrf)
    assert c.get("/api/v1/admin/fcm").json["last_check"]["ok"] is False
    ns.fcm.set_token_source_factory(lambda info: (lambda: "tok"))
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert c.get("/api/v1/admin/fcm").json["last_check"]["ok"] is True
    c.delete("/api/v1/admin/fcm", headers=csrf)
    assert c.get("/api/v1/admin/fcm").json["last_check"] is None


def test_last_check_absent_when_unconfigured(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    j = c.get("/api/v1/admin/fcm").json
    assert j["last_check"] is None and j["service_account_project_id"] is None


def test_get_exposes_service_account_project_id_and_nothing_else_secret(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    j = c.get("/api/v1/admin/fcm").json
    assert j["service_account_project_id"] == "proj-1"
    assert set(j) == {"configured", "source", "stored_ts", "project_id", "service_account_project_id",
                      "client_options", "last_check"}
    assert "svc@" not in json.dumps(j) and PRIV not in json.dumps(j)


def test_put_is_rate_limited(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    codes = [c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and 429 in codes


def test_google_token_http_timeout_is_short_and_explicit():
    from smsgw import fcm
    assert fcm.TOKEN_HTTP_TIMEOUT_S == 10
    seen = {}

    class Resp:
        status_code, headers, content = 200, {}, b"{}"

    class Sess:
        def close(self):
            pass

        def request(self, method, url, **kw):
            seen.update(kw)
            return Resp()
    req = fcm.bounded_request(Sess())
    req("https://oauth2.googleapis.com/token", method="POST", body=b"x", headers={})
    assert seen["timeout"] == 10
    req("https://oauth2.googleapis.com/token", method="POST", body=b"x", headers={}, timeout=120)
    assert seen["timeout"] == 10


def test_provider_last_error_wording_is_accurate(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    repo = ns.repos.settings
    repo.set("fcm_service_account", "!!!not-base64!!!")
    ns.fcm.invalidate()
    assert ns.fcm.get() is None
    assert "decrypt" in ns.fcm.last_error and "OAuth" not in ns.fcm.last_error
    # decryptable but missing fields
    import base64
    blob = ns.services.crypto.encrypt(json.dumps({"type": "service_account", "project_id": "p"}).encode(), b"fcm_service_account")
    repo.set("fcm_service_account", base64.b64encode(blob).decode())
    ns.fcm.invalidate()
    assert ns.fcm.get() is None
    assert "missing" in ns.fcm.last_error and "private_key" in ns.fcm.last_error and "OAuth" not in ns.fcm.last_error
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is False
