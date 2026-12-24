import json

from test_tokens_and_fcm import GOOD_SA, OPTS, _no_file_env

LINKS = [
    "https://console.firebase.google.com/",
    "https://console.cloud.google.com/apis/library/fcm.googleapis.com",
    "https://console.firebase.google.com/project/_/settings/serviceaccounts/adminsdk",
    "https://console.cloud.google.com/iam-admin/iam",
]


def test_firebase_guide_page_links_and_admin_only(env, user_client):
    app, c, _ = env
    r0 = app.test_client().get("/admin/firebase-guide")
    assert r0.status_code == 302 and r0.headers["Location"].startswith("/login")
    uc, _ = user_client
    assert uc.get("/admin/firebase-guide").status_code == 403
    r = c.get("/admin/firebase-guide")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "text/html" in r.headers["Content-Type"]
    for link in LINKS:
        assert f'href="{link}"' in html, link
    for needle in ("com.a42r.smsgateway", "roles/firebasecloudmessaging.admin", "Firebase Cloud Messaging API (V1)",
                   "Project ID", "applicationId", "apiKey", "gcmSenderId", "SHA-1", "Probe",
                   "push_unavailable", "works without Firebase", "Never Owner", "may have moved"):
        assert needle in html, needle
    assert "target=\"_blank\"" in html and 'rel="noopener noreferrer"' in html
    assert "<script>" not in html
    assert "/admin/firebase-guide" in c.get("/admin/fcm").get_data(as_text=True)


def test_banner_shown_while_push_unconfigured_and_hidden_after(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    html = c.get("/admin/users").get_data(as_text=True)
    assert 'id="push-banner"' in html and 'href="/admin/firebase-guide"' in html
    assert 'id="push-banner-dismiss"' in html
    for path in ("/admin/settings", "/admin/fcm", "/admin/audit"):
        assert 'id="push-banner"' in c.get(path).get_data(as_text=True), path
    # not for non-admins
    uc = app.test_client()
    uc.post("/api/v1/auth/signup", json={"username": "normal", "email": "normal@example.com", "password": "correct horse battery"})
    uc.post("/api/v1/auth/login", json={"username": "normal", "password": "correct horse battery"})
    assert 'id="push-banner"' not in uc.get("/").get_data(as_text=True)
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA}).status_code == 200
    assert 'id="push-banner"' not in c.get("/admin/users").get_data(as_text=True)


def test_banner_hidden_when_configured_from_file(env):
    _, c, _ = env
    assert 'id="push-banner"' not in c.get("/admin/users").get_data(as_text=True)


def test_remove_firebase_config_returns_to_not_configured(tmp_path, clock):
    from smsgw.db.repos import Device
    app, c, csrf = _no_file_env(tmp_path, clock)
    ns = app.extensions["smsgw"]
    assert c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": GOOD_SA, "client_options": OPTS}
                 ).status_code == 200
    assert ns.fcm.get() is not None
    assert c.delete("/api/v1/admin/fcm").status_code == 403                                  # csrf
    assert app.test_client().delete("/api/v1/admin/fcm").status_code in (401, 403)
    uc = app.test_client()
    uc.post("/api/v1/auth/signup", json={"username": "normal", "email": "normal@example.com", "password": "correct horse battery"})
    h = {"X-CSRF-Token": uc.post("/api/v1/auth/login", json={
        "username": "normal", "password": "correct horse battery"}).json["csrf_token"]}
    assert uc.delete("/api/v1/admin/fcm", headers=h).status_code == 403
    assert ns.fcm.get() is not None
    r = c.delete("/api/v1/admin/fcm", headers=csrf)
    assert r.status_code == 200 and r.json["configured"] is False and r.json["client_options"] is None
    assert ns.repos.settings.get("fcm_service_account") is None
    assert ns.repos.settings.get("fcm_client_options") is None
    assert ns.fcm.get() is None
    assert c.get("/api/v1/admin/fcm").json["configured"] is False
    assert 'id="push-banner"' in c.get("/admin/users").get_data(as_text=True)
    # sends return 503 push_unavailable again
    from e2e_helpers import user_session
    mc = app.test_client()
    mcsrf = user_session(mc, "member")                  # devices/tokens/pairing are user features (Task 23)
    acct = ns.repos.accounts.by_username("member")
    ns.repos.devices.create(Device(id="dev1", account_id=acct.id, name="Pixel", created_ts=1000))
    tok = mc.post("/api/v1/tokens", headers=mcsrf, json={"scopes": ["send", "read"]}).json["token"]
    r = app.test_client().post("/api/v1/devices/dev1/resync", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 503 and r.json["error"] == "push_unavailable"
    pair = mc.post("/api/v1/devices/pair", headers=mcsrf).json
    assert "fcm" not in json.loads(pair["payload_json"])
    assert c.delete("/api/v1/admin/fcm", headers=csrf).status_code == 200                   # idempotent
