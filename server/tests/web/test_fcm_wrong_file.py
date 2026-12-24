"""Targeted 422s when the wrong Firebase file is pasted into the service-account box (Task 25)."""
import json
from pathlib import Path

from test_tokens_and_fcm import _no_file_env

GS = json.loads((Path(__file__).parent / "js" / "fixtures" / "google-services.sample.json").read_text())
OAUTH_SECRET = "GOCSPX-supersecretvalue"
MSG_GS = ('This is google-services.json (public client config), not a service-account key. Put it in the Client '
          'options box (use "Load from google-services.json"). The service-account key comes from Project '
          'settings → Service accounts → Generate new private key.')


def _put(c, csrf, sa):
    return c.put("/api/v1/admin/fcm", headers=csrf, json={"service_account": sa})


def test_google_services_json_gets_targeted_error(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    for sa in (GS, json.dumps(GS)):
        r = _put(c, csrf, sa)
        assert r.status_code == 422
        assert r.json["error"] == "wrong_file_google_services"
        assert r.json["detail"] == MSG_GS
        text = r.get_data(as_text=True)
        assert GS["client"][0]["api_key"][0]["current_key"] not in text
    assert app.extensions["smsgw"].repos.settings.get("fcm_service_account") is None


def test_oauth_client_secret_json_gets_targeted_error(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    for key in ("installed", "web"):
        r = _put(c, csrf, {key: {"client_id": "1.apps.googleusercontent.com", "client_secret": OAUTH_SECRET}})
        assert r.status_code == 422
        assert r.json["error"] == "wrong_file_oauth_client"
        assert "OAuth client" in r.json["detail"] and "Generate new private key" in r.json["detail"]
        assert OAUTH_SECRET not in r.get_data(as_text=True)


def test_generic_missing_fields_lists_requirements_in_plain_words(tmp_path, clock):
    app, c, csrf = _no_file_env(tmp_path, clock)
    r = _put(c, csrf, {"hello": "world"})
    assert r.status_code == 422 and r.json["error"] == "invalid_service_account"
    d = r.json["detail"]
    assert "missing fields: type, project_id, private_key, client_email" in d
    for needle in ('"type": "service_account"', "project_id", "private_key", "client_email", "Service accounts"):
        assert needle in d, needle
    # a service-account-shaped file with a field missing keeps the generic message
    r2 = _put(c, csrf, {"type": "service_account", "project_id": "p"})
    assert r2.json["error"] == "invalid_service_account" and "private_key" in r2.json["detail"]
