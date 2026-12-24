import base64
import json

from e2e_helpers import SA

PRIV = "-----PRIVATE-KEY-MARKER-----"
GOOD_SA = {**SA, "private_key": PRIV, "client_email": "svc@proj-1.iam.gserviceaccount.com"}
OPTS = {"projectId": "proj-1", "applicationId": "1:123:android:abc", "apiKey": "FIXTURE-PUBLIC-KEY",
        "gcmSenderId": "123"}


# ---------------- tokens ----------------
def test_token_create_list_use_revoke(env, user_client):
    app = env[0]
    c, csrf = user_client      # API keys are a user feature (admins get 403, see tests/admin)
    r = c.post("/api/v1/tokens", headers=csrf, json={"label": "ci", "scopes": ["read"]})
    assert r.status_code == 201, r.json
    raw, tid = r.json["token"], r.json["id"]
    assert raw.startswith("smsgw_")
    listing = c.get("/api/v1/tokens")
    assert listing.status_code == 200
    row = listing.json["tokens"][0]
    assert row["id"] == tid and row["label"] == "ci" and row["scopes"] == ["read"] and not row["revoked"]
    assert raw not in listing.get_data(as_text=True) and "token_hash" not in row
    bearer = app.test_client()
    assert bearer.get("/api/v1/devices", headers={"Authorization": f"Bearer {raw}"}).status_code == 200
    # tokens cannot manage tokens (session only)
    assert bearer.post("/api/v1/tokens", json={"label": "x", "scopes": ["read"]},
                       headers={"Authorization": f"Bearer {raw}"}).status_code == 401
    assert c.delete(f"/api/v1/tokens/{tid}", headers=csrf).status_code == 200
    assert bearer.get("/api/v1/devices", headers={"Authorization": f"Bearer {raw}"}).status_code == 401
    assert c.get("/api/v1/tokens").json["tokens"][0]["revoked"] is True


def test_token_validation_and_ownership(env, user_client):
    from e2e_helpers import user_session
    app = env[0]
    c, csrf = user_client
    assert c.post("/api/v1/tokens", headers=csrf, json={"scopes": ["root"]}).status_code == 422
    assert c.post("/api/v1/tokens", headers=csrf, json={"scopes": []}).status_code == 422
    assert c.post("/api/v1/tokens", headers=csrf,
                  json={"scopes": ["read"], "device_id": "nope"}).status_code == 422
    tid = c.post("/api/v1/tokens", headers=csrf, json={"label": "a", "scopes": ["send"]}).json["id"]
    other = app.test_client()
    ocsrf = user_session(other, "second")
    assert other.delete(f"/api/v1/tokens/{tid}", headers=ocsrf).status_code == 404
    assert other.get("/api/v1/tokens").json["tokens"] == []
    assert c.delete(f"/api/v1/tokens/{tid}").status_code == 403        # csrf


# ---------------- fcm admin ----------------
def _no_file_env(tmp_path, clock):
    from e2e_helpers import make_app
    app, *_ = make_app(tmp_path, clock, settings={"fcm_service_account": None,
                                                  "signup_requires_approval": False})
    from e2e_helpers import admin_session
    c = app.test_client()
    return app, c, admin_session(c)


def test_fcm_csrf_auth_and_admin_only(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.put("/api/v1/admin/fcm", json={"client_options": OPTS}).status_code == 403   # no csrf
    assert app.test_client().get("/api/v1/admin/fcm").status_code == 401
    assert app.test_client().put("/api/v1/admin/fcm", json={}).status_code in (401, 403)
    uc = app.test_client()
    assert uc.post("/api/v1/auth/signup", json={"username": "normal", "email": "normal@example.com", "password": "correct horse battery"}
                   ).status_code == 201
    ucsrf = {"X-CSRF-Token": uc.post("/api/v1/auth/login", json={
        "username": "normal", "password": "correct horse battery"}).json["csrf_token"]}
    assert uc.get("/api/v1/admin/fcm").status_code == 403
    assert uc.put("/api/v1/admin/fcm", json={"client_options": OPTS}, headers=ucsrf).status_code == 403


def test_fcm_rejects_invalid_service_account_and_stores_nothing(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    for bad in ({"type": "service_account", "project_id": "p"}, {"type": "other", "project_id": "p",
                "private_key": "k", "client_email": "e"}, "not json {", 5):
        r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": bad})
        assert r.status_code == 422, (bad, r.json)
        assert r.json["error"]
    assert ns.repos.settings.get("fcm_service_account") is None
    assert ns.fcm.get() is None
    assert c.get("/api/v1/admin/fcm").json["configured"] is False


def test_fcm_stores_valid_service_account_encrypted(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    assert ns.fcm.get() is None                  # primes the provider cache; PUT must invalidate it
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA})
    assert r.status_code == 200, r.json
    assert r.json["configured"] is True and r.json["project_id"] == "proj-1"
    raw = ns.repos.settings.get("fcm_service_account")
    plain = json.dumps(GOOD_SA).encode()
    assert raw and PRIV not in raw and "svc@proj-1" not in raw
    blob = base64.b64decode(raw, validate=True)
    assert PRIV.encode() not in blob
    assert json.loads(ns.services.crypto.decrypt(blob, b"fcm_service_account"))["private_key"] == PRIV
    client = ns.fcm.get()
    assert client is not None and client.project_id == "proj-1"
    got = c.get("/api/v1/admin/fcm")
    text = got.get_data(as_text=True) + r.get_data(as_text=True)
    assert got.json["configured"] is True and got.json["project_id"] == "proj-1"
    assert PRIV not in text and "svc@proj-1" not in text and "private_key" not in text
    assert plain  # silence linters


def test_fcm_accepts_service_account_as_json_string(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": json.dumps(GOOD_SA)})
    assert r.status_code == 200 and r.json["project_id"] == "proj-1"


def test_fcm_client_options_stored_and_in_pairing_payload(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    r = c.put("/api/v1/admin/fcm", headers=csrf, json={"client_options": OPTS})
    assert r.status_code == 200 and r.json["client_options"] == OPTS
    assert json.loads(ns.repos.settings.get("fcm_client_options")) == OPTS
    assert c.get("/api/v1/admin/fcm").json["client_options"] == OPTS
    from e2e_helpers import user_session
    uc = app.test_client()
    qr = uc.post("/api/v1/devices/pair", headers=user_session(uc, "member")).json
    assert json.loads(qr["payload_json"])["fcm"] == OPTS
    acct = ns.repos.accounts.by_username("member")
    assert json.loads(ns.services.pairing.issue(acct.id).payload_json)["fcm"] == OPTS


def test_fcm_client_options_validated(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    for bad in ({**OPTS, "apiKey": ""}, {k: v for k, v in OPTS.items() if k != "gcmSenderId"}, "x", []):
        assert c.put("/api/v1/admin/fcm", headers=csrf,
                     json={"client_options": bad}).status_code == 422
    assert ns.repos.settings.get("fcm_client_options") is None


def test_fcm_empty_put_is_rejected(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={}).status_code == 422


def test_fcm_file_configured_reports_status_without_secrets(env):
    _, c, _ = env                                  # make_settings points at a file service account
    j = c.get("/api/v1/admin/fcm").json
    assert j["configured"] is True and j["project_id"] == "proj-1" and j["source"] == "file"
    assert "client_email" not in json.dumps(j)
