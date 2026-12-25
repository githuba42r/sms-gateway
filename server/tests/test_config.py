from pathlib import Path

import pytest

from smsgw.config import load_settings

BASE = {
    "PUBLIC_URL": "https://sms.example.com",
    "MASTER_KEY_FILE": "/k/master.key",
    "SERVER_KEY_FILE": "/k/server.key",
}


def test_load_settings_defaults():
    s = load_settings(BASE)
    assert s.database_url == "sqlite:///data/smsgw.db"
    assert s.identity_provider == "local"
    assert s.public_url == "https://sms.example.com"
    assert s.master_key_file == Path("/k/master.key")
    assert s.server_key_file == Path("/k/server.key")
    assert s.fcm_service_account is None
    assert s.default_region == "AU"
    assert s.signup_enabled is False
    assert s.signup_requires_approval is True
    assert s.firebase_project_id is None
    assert s.allow_private_webhooks is False
    assert s.heartbeat_default_s == 3600
    assert s.lease_s == 120
    assert s.job_ttl_s == 86400


def test_load_settings_rejects_bad_provider():
    with pytest.raises(ValueError):
        load_settings({**BASE, "IDENTITY_PROVIDER": "ldap"})


def test_load_settings_overrides_and_bools():
    s = load_settings({**BASE, "SIGNUP_ENABLED": "Yes", "ALLOW_PRIVATE_WEBHOOKS": "0",
                       "LEASE_S": "30", "FCM_SERVICE_ACCOUNT": "/k/fcm.json",
                       "IDENTITY_PROVIDER": "firebase"})
    assert s.signup_enabled is True
    assert s.allow_private_webhooks is False
    assert s.lease_s == 30
    assert s.fcm_service_account == Path("/k/fcm.json")
    assert s.identity_provider == "firebase"


def test_missing_required():
    with pytest.raises(ValueError):
        load_settings({"PUBLIC_URL": "x"})


def test_signup_approval_and_firebase_project_settings():
    s = load_settings({**BASE, "SIGNUP_REQUIRES_APPROVAL": "false", "FIREBASE_PROJECT_ID": "proj-1"})
    assert s.signup_requires_approval is False
    assert s.firebase_project_id == "proj-1"


def test_contacts_refresh_setting():
    assert load_settings(BASE).contacts_refresh_s == 21600
    assert load_settings({**BASE, "CONTACTS_REFRESH_S": "0"}).contacts_refresh_s == 0
    assert load_settings({**BASE, "CONTACTS_REFRESH_S": "3600"}).contacts_refresh_s == 3600
    for bad in ("-1", "599", "x"):
        with pytest.raises(ValueError):
            load_settings({**BASE, "CONTACTS_REFRESH_S": bad})
