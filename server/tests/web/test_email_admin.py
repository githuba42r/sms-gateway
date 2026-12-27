"""/admin/email settings API and page, SMTP test email, security notifications (TOTP events) through the outbox."""
import json

import pytest

from e2e_helpers import admin_session, make_app
from jobs.conftest import Clock
from smsgw import totp
from smsgw.mail import FakeMailer

PW = "correct horse battery"
GOOD = {"host": "smtp.example.com", "port": 587, "user": "mailer", "from": "gw@example.com",
        "security": "starttls", "password": "s3cret-smtp-pw"}


def deliver(app, clock):
    return app.extensions["smsgw"].services.mail.deliver_due(clock.t)


@pytest.fixture
def mailenv(tmp_path):
    clock, fm = Clock(), FakeMailer()
    app, *_ = make_app(tmp_path, clock, settings={"signup_requires_approval": False}, mailer=fm)
    c = app.test_client()
    return app, c, admin_session(c), clock, fm


def boss(app):
    return app.extensions["smsgw"].repos.accounts.by_username("boss")


def enrol(c, csrf, clock):
    b = c.post("/api/v1/account/totp/begin", headers=csrf)
    secret = b.json["secret"]
    r = c.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": totp.code_at(secret, clock.t)})
    assert r.status_code == 200, r.json
    clock.t += 30
    return secret, r.json["recovery_codes"]


def test_admin_email_requires_admin_and_csrf(env, user_client):
    app, c, csrf = env
    uc, ucsrf = user_client
    assert app.test_client().get("/api/v1/admin/email").status_code == 401
    assert uc.get("/api/v1/admin/email").status_code == 403
    assert uc.put("/api/v1/admin/email", headers=ucsrf, json=GOOD).status_code == 403
    assert c.put("/api/v1/admin/email", json=GOOD).status_code == 403                 # no CSRF
    assert c.post("/api/v1/admin/email/test", json={"to": "a@example.com"}).status_code == 403


def test_smtp_settings_password_encrypted_and_never_echoed(env):
    app, c, csrf = env
    ns = app.extensions["smsgw"]
    r = c.get("/api/v1/admin/email")
    assert r.json["configured"] is False and r.json["source"] == "none" and r.json["password_set"] is False
    r = c.put("/api/v1/admin/email", headers=csrf, json=GOOD)
    assert r.status_code == 200, r.json
    assert r.json["configured"] is True and r.json["source"] == "settings" and r.json["password_set"] is True
    assert r.json["host"] == "smtp.example.com" and r.json["from"] == "gw@example.com"
    g = c.get("/api/v1/admin/email")
    for resp in (r, g):
        assert "s3cret-smtp-pw" not in resp.get_data(as_text=True) and "password" not in resp.json
    raw = ns.repos.settings.get("smtp_config")
    assert "s3cret-smtp-pw" not in raw and json.loads(raw)["password_enc"]
    assert ns.services.mail.config().password == "s3cret-smtp-pw"            # decrypts with the master key
    no_pw = {k: v for k, v in GOOD.items() if k != "password"} | {"host": "smtp2.example.com"}
    assert c.put("/api/v1/admin/email", headers=csrf, json=no_pw).json["password_set"] is True   # kept
    assert ns.services.mail.config().password == "s3cret-smtp-pw"
    assert c.put("/api/v1/admin/email", headers=csrf, json=no_pw | {"password": ""}).json["password_set"] is False
    assert c.delete("/api/v1/admin/email", headers=csrf).json["source"] == "none"
    assert ns.repos.settings.get("smtp_config") is None


@pytest.mark.parametrize("bad", [
    {"host": ""}, {"host": "a b"}, {"host": "h\r\nx"}, {"port": 0}, {"port": 70000}, {"port": "x"},
    {"security": "tls13"}, {"from": "not-an-address"}, {"from": "a@b.cd\r\nBcc: x@y.zz"}, {"user": "u\r\n"},
    {"password": "p\r\n"}])
def test_admin_email_validation(env, bad):
    app, c, csrf = env
    r = c.put("/api/v1/admin/email", headers=csrf, json=GOOD | bad)
    assert r.status_code == 422, (bad, r.json)
    assert app.extensions["smsgw"].repos.settings.get("smtp_config") is None


def test_test_email_sends_and_reports_failure_without_secrets(mailenv):
    app, c, csrf, clock, fm = mailenv
    r = c.post("/api/v1/admin/email/test", headers=csrf, json={"to": "Admin@Example.com"})
    assert r.status_code == 200 and r.json == {"ok": True}
    assert fm.sent[0]["to"] == "admin@example.com" and "test" in fm.sent[0]["subject"].lower()
    assert c.post("/api/v1/admin/email/test", headers=csrf, json={"to": "bad"}).status_code == 422
    fm.fail = RuntimeError("550 relay denied for s3cret")
    r = c.post("/api/v1/admin/email/test", headers=csrf, json={"to": "a@example.com"})
    assert r.status_code == 502 and r.json["error"] == "smtp_failed" and r.json["detail"] == "RuntimeError"
    assert "s3cret" not in r.get_data(as_text=True)


def test_test_email_without_smtp_is_conflict(env):
    app, c, csrf = env
    assert c.post("/api/v1/admin/email/test", headers=csrf, json={"to": "a@example.com"}).status_code == 409


def test_test_email_is_rate_limited(mailenv):
    app, c, csrf, clock, fm = mailenv
    codes = [c.post("/api/v1/admin/email/test", headers=csrf, json={"to": "a@example.com"}).status_code
             for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]


def _approve_last(app, c, fm, clock):
    """Approves the newest emailed confirmation link (a verified-email account's own change waits for it)."""
    import re
    deliver(app, clock)
    tok = re.findall(r"/approve/([A-Za-z0-9_-]+)", "\n".join(m["text"] for m in fm.to("boss@example.com")))[-1]
    assert c.post("/api/v1/account/approve", json={"token": tok, "decision": "approve"}).status_code == 200


def test_security_notifications_sent_for_totp_enabled_and_disabled(mailenv):
    app, c, csrf, clock, fm = mailenv
    app.extensions["smsgw"].repos.accounts.set_email(boss(app).id, "boss@example.com", verified=True)
    secret = c.post("/api/v1/account/totp/begin", headers=csrf).json["secret"]
    r = c.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": totp.code_at(secret, clock.t)})
    assert r.status_code == 202                                   # a verified address: the link, not a password or code, confirms it
    _approve_last(app, c, fm, clock)
    deliver(app, clock)
    subjects = lambda: [m["subject"].lower() for m in fm.to("boss@example.com")]  # noqa: E731
    assert any("enabled" in x and "authenticator" in m["text"].lower() for x, m in zip(subjects(), fm.to("boss@example.com")))
    clock.t += 30
    assert c.post("/api/v1/account/totp/disable", headers=csrf, json={}).status_code == 202
    _approve_last(app, c, fm, clock)
    deliver(app, clock)
    assert any("disabled" in x for x in subjects())


def test_no_notification_for_unverified_or_missing_email(mailenv):
    app, c, csrf, clock, fm = mailenv
    secret, _ = enrol(c, csrf, clock)                           # boss has no email at all
    assert deliver(app, clock) == 0 and fm.sent == []
    app.extensions["smsgw"].repos.accounts.set_email(boss(app).id, "boss@example.com", verified=False)
    c.post("/api/v1/account/totp/disable", headers=csrf, json={"password": PW, "code": totp.code_at(secret, clock.t)})
    assert deliver(app, clock) == 0 and fm.sent == []           # unverified address: nothing is sent


def test_no_smtp_queues_nothing(env, clock):
    app, c, csrf = env
    app.extensions["smsgw"].repos.accounts.set_email(boss(app).id, "boss@example.com", verified=True)
    enrol(c, csrf, clock)
    assert app.extensions["smsgw"].repos.outbox.due(10**9) == []


def test_email_admin_page(mailenv):
    app, c, csrf, clock, fm = mailenv
    r = c.get("/admin/email")
    assert r.status_code == 200 and b'data-page="admin-email"' in r.data
    assert app.test_client().get("/admin/email").status_code == 302
