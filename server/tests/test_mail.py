import dataclasses
import json
import logging
from pathlib import Path

import pytest

from smsgw.config import Settings, load_settings
from smsgw.crypto.envelope import EnvelopeCrypto
from smsgw.mail import (BACKOFF_S, FakeMailer, MailService, SmtpConfig, SmtpMailer, check_header,
                        config_from_env)
from smsgw.scheduler import Scheduler
from smtp_sink import SmtpSink, client_context, self_signed

KEY = b"k" * 32


def S(**kw):
    return Settings(public_url="https://sms.example.com", master_key_file=Path("m"), server_key_file=Path("s"), **kw)


@pytest.fixture
def now():
    t = [1000.0]
    return type("N", (), {"__call__": lambda self: t[0], "set": lambda self, v: t.__setitem__(0, v)})()


def svc(repos, now, settings=None, mailer=None):
    return MailService(repos.settings, repos.outbox, EnvelopeCrypto(KEY), settings or S(), now, mailer=mailer)


# ---- header safety ----
@pytest.mark.parametrize("field", ["to", "subject"])
@pytest.mark.parametrize("evil", ["x\r\nBcc: evil@example.com", "x\nBcc: e@example.com", "a\rb"])
def test_mailer_rejects_header_injection(field, evil):
    args = {"to": "a@example.com", "subject": "hi", "text": "body"}
    args[field] = evil
    with pytest.raises(ValueError):
        FakeMailer().send(**args)
    with pytest.raises(ValueError):
        SmtpMailer(SmtpConfig("127.0.0.1", 1, "me@example.com"), timeout=1).send(**args)   # fails before any connect
    with pytest.raises(ValueError):
        SmtpMailer(SmtpConfig("127.0.0.1", 1, "me@example.com\r\nX: y"), timeout=1).send("a@example.com", "s", "t")
    with pytest.raises(ValueError):
        check_header("To", "a\r\nb")


def test_service_refuses_to_queue_injected_headers(repos, now):
    s = svc(repos, now, mailer=FakeMailer())
    assert s.send("a@example.com\r\nBcc: x@example.com", "s", "t") is False
    assert s.send("a@example.com", "s\r\nBcc: x@example.com", "t") is False
    assert repos.outbox.due(10**9) == []


# ---- real SMTP against a local sink ----
def test_smtp_plain_and_auth_against_local_sink():
    sink = SmtpSink(auth=("user", "p@ss"))
    try:
        cfg = SmtpConfig("127.0.0.1", sink.port, "gw@example.com", "none", "user", "p@ss")
        SmtpMailer(cfg).send("bob@example.com", "Hello", "line one\nhttps://sms.example.com/invite/abc")
        assert sink.auth_seen == [("user", "p@ss")]
        [m] = sink.messages
        assert m["to"] == ["<bob@example.com>"] and m["from"] == "<gw@example.com>" and m["tls"] is False
        assert "Subject: Hello" in m["data"] and "https://sms.example.com/invite/abc" in m["data"]
        with pytest.raises(Exception):      # wrong password is an error, not silence
            SmtpMailer(dataclasses.replace(cfg, password="wrong")).send("b@example.com", "s", "t")
    finally:
        sink.close()


def test_smtp_starttls_verifies_certificate_and_never_downgrades(tmp_path):
    cert, key = self_signed(tmp_path)
    sink = SmtpSink(starttls=True, cert=cert, key=key)
    try:
        cfg = SmtpConfig("localhost", sink.port, "gw@example.com", "starttls")
        SmtpMailer(cfg, ssl_context=client_context(cert)).send("bob@example.com", "s", "t")
        assert sink.messages[0]["tls"] is True and any(l == "C: STARTTLS" for l in sink.transcript)
        with pytest.raises(Exception):      # default trust store does not know the self-signed cert
            SmtpMailer(cfg).send("bob@example.com", "s", "t")
        assert len(sink.messages) == 1
    finally:
        sink.close()
    plain = SmtpSink()                      # server without STARTTLS: refuse rather than send in clear
    try:
        with pytest.raises(Exception):
            SmtpMailer(SmtpConfig("localhost", plain.port, "gw@example.com", "starttls")).send("b@example.com", "s", "t")
        assert plain.messages == []
    finally:
        plain.close()


def test_smtp_implicit_tls(tmp_path):
    cert, key = self_signed(tmp_path)
    sink = SmtpSink(implicit_tls=True, cert=cert, key=key)
    try:
        SmtpMailer(SmtpConfig("localhost", sink.port, "gw@example.com", "ssl"),
                   ssl_context=client_context(cert)).send("bob@example.com", "s", "t")
        assert sink.messages[0]["tls"] is True
    finally:
        sink.close()


def test_smtp_timeout_is_ten_seconds_by_default():
    from smsgw.mail import SMTP_TIMEOUT_S
    assert SMTP_TIMEOUT_S == 10 and SmtpMailer(SmtpConfig("h", 1, "a@b.cd"))._timeout == 10


# ---- outbox ----
def test_outbox_payload_is_encrypted_and_delivery_does_not_log_bodies(repos, now, caplog):
    fm = FakeMailer()
    s = svc(repos, now, mailer=fm)
    assert s.send("bob@example.com", "Invite", "SECRET-LINK https://x/invite/tok") is True
    [row] = repos.outbox.due(10**9)
    assert b"SECRET-LINK" not in row.payload_enc and b"bob@example.com" not in row.payload_enc
    caplog.set_level(logging.DEBUG)
    assert s.deliver_due(now()) == 1
    assert fm.sent == [{"to": "bob@example.com", "subject": "Invite", "text": "SECRET-LINK https://x/invite/tok", "html": None}]
    assert repos.outbox.due(10**9) == []
    assert "SECRET-LINK" not in caplog.text and "bob@example.com" not in caplog.text


def test_not_configured_queues_nothing(repos, now):
    s = svc(repos, now)
    assert s.configured() is False and s.send("a@example.com", "s", "t") is False
    assert repos.outbox.due(10**9) == []


def test_delivery_retries_with_backoff_then_gives_up_after_three(repos, now, caplog):
    fm = FakeMailer(fail=[RuntimeError("smtp down bob@example.com"), RuntimeError("down"), RuntimeError("down")])
    s = svc(repos, now, mailer=fm)
    s.send("bob@example.com", "s", "BODY")
    caplog.set_level(logging.DEBUG)
    assert s.deliver_due(1000) == 0
    [row] = repos.outbox.due(10**9)
    assert row.attempts == 1 and row.next_attempt_ts == 1000 + BACKOFF_S[0]
    assert s.deliver_due(1000 + BACKOFF_S[0] - 1) == 0 and fm.sent == []           # not due yet
    assert s.deliver_due(1100) == 0
    [row] = repos.outbox.due(10**9)
    assert row.attempts == 2 and row.next_attempt_ts == 1100 + BACKOFF_S[1]
    assert s.deliver_due(2000) == 0
    assert repos.outbox.due(10**9) == []                                           # failed for good
    failed = [r for r in [repos.outbox.get(i) for i in _ids(repos)] if r]
    assert failed and failed[0].status == "failed" and failed[0].payload_enc == b""
    assert fm.sent == []
    assert "bob@example.com" not in caplog.text and "BODY" not in caplog.text and "RuntimeError" in caplog.text


def _ids(repos):
    from sqlalchemy import text
    with repos.outbox.engine.connect() as c:
        return [r[0] for r in c.execute(text("select id from outbox"))]


def test_retry_then_success(repos, now):
    fm = FakeMailer(fail=[RuntimeError("blip")])
    s = svc(repos, now, mailer=fm)
    s.send("bob@example.com", "s", "t")
    assert s.deliver_due(1000) == 0 and s.deliver_due(1000 + BACKOFF_S[0]) == 1
    assert len(fm.sent) == 1 and repos.outbox.due(10**9) == []


def test_claimed_row_is_not_sent_twice(repos, now):
    fm = FakeMailer()
    s = svc(repos, now, mailer=fm)
    s.send("bob@example.com", "s", "t")
    [row] = repos.outbox.due(10**9)
    assert repos.outbox.claim(row.id, expected_next_ts=row.next_attempt_ts, new_next_ts=1200)   # another worker
    assert s.deliver_due(1000) == 0 and fm.sent == []


# ---- configuration ----
def test_env_settings_load_and_validate():
    env = {"PUBLIC_URL": "https://x", "MASTER_KEY_FILE": "m", "SERVER_KEY_FILE": "s", "SMTP_HOST": "mail.example.com",
           "SMTP_PORT": "2525", "SMTP_USER": "u", "SMTP_PASSWORD": "pw", "SMTP_FROM": "gw@example.com",
           "SMTP_SECURITY": "SSL"}
    st = load_settings(env)
    assert (st.smtp_host, st.smtp_port, st.smtp_user, st.smtp_password, st.smtp_from, st.smtp_security) == (
        "mail.example.com", 2525, "u", "pw", "gw@example.com", "ssl")
    assert "pw" not in repr(st)
    assert config_from_env(st).port == 2525
    assert load_settings({**env, "SMTP_PORT": "", "SMTP_SECURITY": ""}).smtp_security == "starttls"
    assert config_from_env(load_settings({k: v for k, v in env.items() if k != "SMTP_HOST"})) is None
    with pytest.raises(ValueError):
        load_settings({**env, "SMTP_SECURITY": "tls13"})


def test_settings_row_overrides_env_and_password_is_encrypted_not_echoed(repos, now):
    s = svc(repos, now, S(smtp_host="env.example.com", smtp_from="env@example.com", smtp_password="envpw"))
    assert s.source() == "env" and s.config().host == "env.example.com"
    s.update(host="db.example.com", port=None, user="u", sender="db@example.com", security="ssl", password="dbpw")
    assert s.source() == "settings" and (s.config().host, s.config().port, s.config().password) == ("db.example.com", 465, "dbpw")
    raw = repos.settings.get("smtp_config")
    assert "dbpw" not in raw and "envpw" not in raw and json.loads(raw)["password_enc"]
    d = s.describe()
    assert d["password_set"] is True and "dbpw" not in json.dumps(d) and "password" not in d
    s.update(host="db2.example.com", port=2525, user="u", sender="db@example.com", security="none", password=None)
    assert s.config().password == "dbpw"                    # omitted password keeps the stored one
    s.update(host="db2.example.com", port=2525, user="", sender="db@example.com", security="none", password="")
    assert s.config().password is None and s.describe()["password_set"] is False
    s.clear()
    assert s.source() == "env" and s.config().host == "env.example.com"


# ---- scheduler wiring ----
def test_scheduler_runs_outbox_step_under_the_lease(repos):
    from test_scheduler import Rec
    rec, calls = Rec(), []

    class M:
        def deliver_due(self, now, budget_s=None):
            calls.append((now, budget_s))
            return 0

    sch = Scheduler(rec, rec, rec, repos.settings, lambda: 1000.0, mail=M())
    assert sch.tick(1000) is True and len(calls) == 1 and calls[0][0] >= 1000
    other = Scheduler(rec, rec, rec, repos.settings, lambda: 1001.0, mail=M())
    assert other.tick(1001) is False and len(calls) == 1                 # a second scheduler does not send
