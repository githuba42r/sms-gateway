import json

from test_tokens_and_fcm import GOOD_SA, OPTS, _no_file_env

from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[2] / "smsgw" / "web" / "templates"
GUIDE_LINKS = [
    "https://console.cloud.google.com/apis/library/fcm.googleapis.com",
    "https://console.cloud.google.com/iam-admin/iam",
]
SETTINGS_LINKS = [
    "https://console.firebase.google.com/",
    "https://console.firebase.google.com/project/_/settings/serviceaccounts/adminsdk",
    "https://console.cloud.google.com/iam-admin/serviceaccounts",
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
    for link in GUIDE_LINKS:
        assert f'href="{link}"' in html, link
    for needle in ("roles/firebasecloudmessaging.admin", "Firebase Cloud Messaging API (V1)", "SHA-1",
                   "push_unavailable", "works without Firebase", "Never Owner", "Google changes console wording",
                   "iam.disableServiceAccountKeyCreation", "no client for package com.a42r.smsgateway",
                   "Start at Push messaging settings", 'id="troubleshooting"', 'id="advanced"', 'id="google-signin-setup"',
                   'id="login-security"', 'href="/admin/auth#step-4"'):
        assert needle in html, needle
    assert "target=\"_blank\"" in html and 'rel="noopener noreferrer"' in html
    assert "<script>" not in html
    assert 'href="/admin/fcm#step-1"' in html
    assert "/admin/firebase-guide" in c.get("/admin/fcm").get_data(as_text=True)


def test_guide_has_no_duplicated_numbered_steps(env):
    _, c, _ = env
    html = c.get("/admin/firebase-guide").get_data(as_text=True)
    assert "<ol" not in html
    assert 'class="steps"' not in html
    assert "Generate new private key" in html            # only in table / troubleshooting text, not as a step list
    assert "Probe" not in html


def test_settings_page_has_exactly_three_wizard_steps_with_done_lines_and_links(env):
    _, c, _ = env
    html = c.get("/admin/fcm").get_data(as_text=True)
    assert html.count('class="card step wizard-panel"') == 3
    assert html.index('id="step-1"') < html.index('id="step-2"') < html.index('id="step-3"')
    assert "Step 1" in html and "Step 2" in html and "Step 3" in html
    assert html.count('class="done-when') == 3
    for link in SETTINGS_LINKS:
        assert f'href="{link}"' in html, link
    for needle in ("Route A", "Route B", "firebase-adminsdk-", "Generate new private key", "N service accounts",
                   "iam.disableServiceAccountKeyCreation", "Service Account Key Admin", "Add app",
                   "com.a42r.smsgateway", "Load from google-services.json", "Review the values",
                   "Validate and store", "Re-initialise", "Pairing a phone", 'id="adv-api-enabled"'):
        assert needle in html, needle
    assert html.count("<details") >= 1 and "Advanced (usually skip)" in html
    assert 'id="step1-done"' in html and 'id="step2-done"' in html and 'id="step3-done"' in html and 'id="overall-status"' in html
    # deep links are built client-side, only from a validated id
    assert 'id="lnk-firebase"' in html and 'id="lnk-cloud"' in html and 'id="lnk-fcmapi"' in html
    assert "fcmsteps.js" in html
    assert 'href="/admin/firebase-guide#advanced"' in html or 'href="/admin/firebase-guide#troubleshooting"' in html


def test_both_pages_share_the_files_table_partial(env):
    _, c, _ = env
    assert (TEMPLATES / "_firebase_files_table.html").is_file()
    for page in ("admin_fcm.html", "firebase_guide.html"):
        src = (TEMPLATES / page).read_text()
        assert '{% include "_firebase_files_table.html" %}' in src, page
        assert "Which file is which?" not in src, page       # single source: only the partial carries the text
    assert "Which file is which?" in (TEMPLATES / "_firebase_files_table.html").read_text()
    for path in ("/admin/fcm", "/admin/firebase-guide"):
        html = c.get(path).get_data(as_text=True)
        assert html.count('id="which-file"') == 1 and "Which file is which?" in html, path
        assert "Service-account key" in html and "google-services.json" in html


def test_guide_does_not_duplicate_advanced_notes_on_settings_page(env):
    _, c, _ = env
    guide = c.get("/admin/firebase-guide").get_data(as_text=True)
    settings = c.get("/admin/fcm").get_data(as_text=True)
    assert "roles/firebasecloudmessaging.admin" in guide and "roles/firebasecloudmessaging.admin" not in settings
    assert "SHA-1" in guide and "SHA-1" not in settings


def test_banner_shown_while_push_unconfigured_and_hidden_after(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    html = c.get("/admin/users").get_data(as_text=True)
    assert 'id="push-banner"' in html and 'href="/admin/fcm#step-1"' in html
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
    r = c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"})
    assert r.status_code == 200 and r.json["configured"] is False and r.json["client_options"] == OPTS
    r = c.delete("/api/v1/admin/fcm/client-options", headers=csrf, json={"confirm": "reset"})
    assert r.status_code == 200 and r.json["client_options"] is None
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
    assert c.delete("/api/v1/admin/fcm", headers=csrf, json={"confirm": "reset"}).status_code == 200   # idempotent


def test_guide_names_the_google_button_by_its_visible_word():
    html = (TEMPLATES / "firebase_guide.html").read_text()
    assert "Continue with Google" not in html and "<strong>Google</strong>" in html
