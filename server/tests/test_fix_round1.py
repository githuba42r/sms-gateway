"""Task 21 fix round 1: invite lifetime on the Google path, honest email_verified, unverified-address squatting,
insecure SMTP auth, send deadline, email-change token binding."""
import logging
import threading
import time

import pytest

from smsgw.config import Settings, load_settings
from smsgw.identity import FirebaseIdentity, hash_password
from smsgw.mail import FakeMailer, MailService, SmtpConfig, SmtpMailer
from smsgw.scheduler import Scheduler
from smtp_sink import SmtpSink
from test_invites import NEWPW, PW, build, invite, link_for, login, signup
from test_totp_recovery import LINK, build as build_totp, change, verify_link

DAY = 86400


# ---------------- I1: Google link needs a live invitation ----------------
def _fb(repos, now, claims=None):
    return FirebaseIdentity("p", repos.accounts, signup_enabled=False, account_tokens=repos.account_tokens, now=now,
                            verifier=lambda t, r, audience: {"aud": audience, "user_id": "g-1", "email": "ivy@example.com",
                                                             "email_verified": True, **(claims or {})})


def test_google_link_fails_after_invite_expiry_and_after_revoke(repos):
    a = repos.accounts.create("ivy", status="invited", email="ivy@example.com", now=100)
    repos.account_tokens.issue(a.id, "invite", "h", expires_ts=100 + 7 * DAY, now=100)
    assert _fb(repos, lambda: 100 + 7 * DAY + 1).check({"id_token": "x"}) == (None, "signup_disabled")
    assert repos.accounts.get(a.id).status == "invited"
    # revoked invitation (token killed) -> not linkable either
    repos.account_tokens.issue(a.id, "invite", "h2", expires_ts=10**12, now=200)
    repos.account_tokens.revoke(a.id, "invite", 201)
    assert _fb(repos, lambda: 300).check({"id_token": "x"}) == (None, "signup_disabled")
    # a resend makes a new live token: linkable again, and it consumes it (the old emailed link is dead)
    repos.account_tokens.issue(a.id, "invite", "h3", expires_ts=10**12, now=300)
    acct, reason = _fb(repos, lambda: 301).check({"id_token": "x"})
    assert reason is None and acct.status == "active"
    assert repos.account_tokens.consume("h3", ("invite",), now=302) is None


def test_consume_live_for_account(repos, account):
    repos.account_tokens.issue(account.id, "invite", "h", expires_ts=200, now=100, meta='{"emailed":true}')
    assert repos.account_tokens.consume_live_for_account(account.id, "verify_email", 150) is None
    assert repos.account_tokens.consume_live_for_account(account.id, "invite", 200) is None
    t = repos.account_tokens.consume_live_for_account(account.id, "invite", 150)
    assert t.meta == '{"emailed":true}'
    assert repos.account_tokens.consume_live_for_account(account.id, "invite", 150) is None


# ---------------- I2: email_verified only when proven ----------------
def test_invite_without_smtp_leaves_email_unverified_and_reverify_works(tmp_path):
    w = build(tmp_path, smtp=False, signup_enabled=False)
    r = invite(w)
    tok = r.json["invite_link"].rsplit("/", 1)[1]
    assert w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW}).status_code == 200
    a = w.repos.accounts.get(r.json["id"])
    assert (a.status, a.email_verified) == ("active", False)


def test_emailed_invite_marks_email_verified(tmp_path):
    w = build(tmp_path, signup_enabled=False)
    uid = invite(w).json["id"]
    _, tok = link_for(w, "ivy@example.com")
    w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW})
    assert w.repos.accounts.get(uid).email_verified is True


def test_copied_link_invite_after_smtp_added_is_still_unverified(tmp_path):
    w = build(tmp_path, smtp=False, signup_enabled=False)
    r = invite(w)
    tok = r.json["invite_link"].rsplit("/", 1)[1]
    w.ns.services.mail._injected = FakeMailer()          # SMTP configured later: the token's meta decides
    w.app.test_client().post("/api/v1/auth/invite/accept", json={"token": tok, "password": NEWPW})
    assert w.repos.accounts.get(r.json["id"]).email_verified is False


def test_own_unverified_address_can_be_reverified_and_notices_go_to_new_address(tmp_path):
    w = build_totp(tmp_path, verified=False)
    assert w.admin.get("/api/v1/account/email").json["email_verified"] is False
    w.clock.t += 30
    from smsgw import totp
    r = change(w, new="BOSS@example.com", code=totp.code_at(w.secret, w.clock.t))
    assert r.status_code == 202
    tok = verify_link(w, "BOSS@example.com")
    assert w.app.test_client().post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 200
    a = w.repos.accounts.get(w.boss_id)
    assert a.email_verified is True
    # a different new address: the notice reaches it although the old one was unverified
    w2 = build_totp(tmp_path / "b", verified=False)
    w2.clock.t += 30
    change(w2, new="new@example.com", code=totp.code_at(w2.secret, w2.clock.t))
    tok2 = verify_link(w2, "new@example.com")
    w2.app.test_client().post("/api/v1/auth/verify-email", json={"token": tok2})
    w2.deliver()
    assert any("changed" in m["subject"].lower() for m in w2.fm.to("new@example.com"))
    assert not any("changed" in m["subject"].lower() for m in w2.fm.to("boss@example.com"))   # unverified old: not mailed


def test_verified_own_address_change_to_itself_sends_nothing(tmp_path):
    w = build_totp(tmp_path)
    w.clock.t += 30
    from smsgw import totp
    assert change(w, new="boss@example.com", code=totp.code_at(w.secret, w.clock.t)).status_code == 202
    w.deliver()
    assert not any(LINK.search(m["text"]) and LINK.search(m["text"]).group(1) == "verify-email" for m in w.fm.sent)


def test_email_change_token_bound_to_password(tmp_path):
    w = build_totp(tmp_path)
    w.clock.t += 30
    from smsgw import totp
    change(w, new="n@example.com", code=totp.code_at(w.secret, w.clock.t))
    tok = verify_link(w, "n@example.com")
    w.repos.accounts.set_password_hash(w.boss_id, hash_password("a brand new passphrase", 1000))
    assert w.app.test_client().post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400
    assert w.repos.accounts.get(w.boss_id).email == "boss@example.com"


# ---------------- I3: squatting ----------------
def test_signup_and_invite_take_over_stale_unverified_address_only(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    signup(anon, "squat", "victim@example.com")
    # a live unverified holder (< 24 h) is NOT taken over: generic answer, nothing created
    w.clock.t += DAY - 60
    assert signup(anon, "real", "victim@example.com").status_code == 201
    assert w.repos.accounts.by_username("real") is None and w.repos.accounts.by_username("squat")
    w.clock.t += 120                                          # now older than 24 h
    r = signup(anon, "real", "Victim@example.com")
    assert r.status_code == 201 and r.json["status"] == "unverified"
    assert w.repos.accounts.by_username("squat") is None
    assert w.repos.accounts.by_username("real").email_norm == "victim@example.com"
    from sqlalchemy import text
    with w.ns.engine.connect() as c:                          # the squatter's tokens went with the account
        assert c.execute(text("select count(*) from account_tokens a left join accounts x on x.id=a.account_id "
                              "where x.id is null")).scalar() == 0
    # invites take over too (stale unverified), but never an active holder
    signup(anon, "squat2", "other@example.com")
    w.clock.t += DAY + 5
    w.csrf = w.csrf
    assert invite(w, "ivy", "other@example.com").status_code == 201
    assert invite(w, "ivy2", "boss-mail@example.com").status_code == 201
    w.repos.accounts.set_email(w.repos.accounts.by_username("boss").id, "act@example.com", verified=True)
    assert invite(w, "ivy3", "act@example.com").status_code == 409


def test_active_holder_is_never_taken_over(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    w.repos.accounts.create("act", status="active", email="a@example.com", password_hash="x", now=1)
    w.clock.t += 10 * DAY
    assert signup(anon, "new", "a@example.com").status_code == 201
    assert w.repos.accounts.by_username("new") is None and w.repos.accounts.by_username("act")


def test_stale_rejected_holder_is_taken_over(tmp_path):
    w = build(tmp_path)
    a = w.repos.accounts.create("rej", status="rejected", email="r@example.com", now=int(w.clock.t))
    w.clock.t += DAY + 1
    assert signup(w.app.test_client(), "new", "r@example.com").status_code == 201
    assert w.repos.accounts.get(a.id) is None and w.repos.accounts.by_username("new")


def test_purge_unverified_and_rejected(tmp_path):
    w = build(tmp_path)
    life = w.ns.services.lifecycle
    old = w.repos.accounts.create("old", status="unverified", email="o@example.com", now=1000)
    young = w.repos.accounts.create("young", status="unverified", email="y@example.com", now=1000 + 2 * DAY - 10)
    act = w.repos.accounts.create("act", status="active", email="x@example.com", now=1)
    rej = w.repos.accounts.create("rej", status="rejected", email="rj@example.com", now=1)
    w.repos.account_tokens.issue(old.id, "verify_email", "h", expires_ts=10**12, now=1000)
    life.purge_unverified(1000 + 2 * DAY)
    assert w.repos.accounts.get(old.id) is None and w.repos.accounts.get(young.id) and w.repos.accounts.get(act.id)
    assert w.repos.account_tokens.consume("h", ("verify_email",), now=2000) is None
    r = w.repos.accounts.get(rej.id)
    assert r.status == "rejected" and r.email is None and r.email_norm is None
    assert w.repos.accounts.get(act.id).email_norm == "x@example.com"


def test_scheduler_purges_hourly_under_the_lease(repos):
    from test_scheduler import Rec
    rec, calls = Rec(), []

    class H:
        def purge_unverified(self, now):
            calls.append(now)

    s = Scheduler(rec, rec, rec, repos.settings, lambda: 1000.0, housekeeping=H())
    s.tick(1000)
    s.tick(1015)
    assert len(calls) == 1
    s.tick(1000 + 3601)
    assert len(calls) == 2


# ---------------- minors ----------------
ENV = {"PUBLIC_URL": "https://x", "MASTER_KEY_FILE": "m", "SERVER_KEY_FILE": "s"}


def test_config_warns_for_credentials_over_plaintext(caplog):
    caplog.set_level(logging.WARNING)
    load_settings({**ENV, "SMTP_HOST": "mail.example.com", "SMTP_SECURITY": "none", "SMTP_USER": "u",
                   "SMTP_PASSWORD": "pw", "SMTP_FROM": "a@example.com"})
    assert "SMTP_SECURITY=none" in caplog.text and "pw" not in caplog.text.replace("SMTP_PASSWORD", "")
    caplog.clear()
    load_settings({**ENV, "SMTP_HOST": "mail.example.com", "SMTP_SECURITY": "starttls", "SMTP_USER": "u"})
    assert caplog.text == ""
    assert load_settings({**ENV, "SMTP_ALLOW_INSECURE_AUTH": "true"}).smtp_allow_insecure_auth is True


def test_auth_without_tls_refused_unless_local_or_allowed():
    sink = SmtpSink(auth=("u", "p"))
    try:
        cfg = SmtpConfig("mail.example.com", sink.port, "gw@example.com", "none", "u", "p")
        with pytest.raises(ValueError):
            SmtpMailer(cfg).send("a@example.com", "s", "t")             # refused before any connection
        assert sink.transcript == []
        import dataclasses
        local = dataclasses.replace(cfg, host="127.0.0.1")
        SmtpMailer(local).send("a@example.com", "s", "t")
        assert len(sink.messages) == 1
    finally:
        sink.close()
    ok = SmtpConfig("mail.example.com", 1, "gw@example.com", "none", "u", "p", allow_insecure_auth=True)
    assert SmtpMailer(ok)._insecure_auth_ok()


def test_admin_email_rejects_plaintext_auth_to_remote_host(tmp_path):
    w = build(tmp_path, smtp=False)
    c, csrf = w.admin, w.csrf
    body = {"host": "mail.example.com", "port": 25, "security": "none", "user": "u", "password": "p",
            "from": "gw@example.com"}
    assert c.put("/api/v1/admin/email", headers=csrf, json=body).status_code == 422
    assert c.put("/api/v1/admin/email", headers=csrf, json=body | {"host": "localhost"}).status_code == 200


def test_from_display_case_is_preserved(tmp_path):
    w = build(tmp_path, smtp=False)
    c, csrf = w.admin, w.csrf
    r = c.put("/api/v1/admin/email", headers=csrf, json={"host": "h.example.com", "from": "Gateway@Example.com"})
    assert r.status_code == 200 and r.json["from"] == "Gateway@Example.com"


def test_admin_email_page_can_clear_the_password(tmp_path):
    w = build(tmp_path, smtp=False)
    c = w.admin
    html = c.get("/admin/email").get_data(as_text=True)
    assert 'id="pw-clear"' in html
    js = c.get("/static/admin_email.js").get_data(as_text=True)
    assert 'body.password = ""' in js


class _Hang:
    def __init__(self):
        self.aborted, self.release = False, threading.Event()

    def send(self, *a, **k):
        self.release.wait(5)

    def abort(self):
        self.aborted = True
        self.release.set()


def test_send_has_a_hard_wall_clock_deadline(repos, monkeypatch):
    import smsgw.mail as m
    monkeypatch.setattr(m, "SEND_DEADLINE_S", 0.3)
    from smsgw.crypto.envelope import EnvelopeCrypto
    h = _Hang()
    s = MailService(repos.settings, repos.outbox, EnvelopeCrypto(b"k" * 32),
                    Settings(public_url="https://x", master_key_file="m", server_key_file="s"), lambda: 1000.0, mailer=h)
    s.send("a@example.com", "s", "t")
    t0 = time.monotonic()
    assert s.deliver_due(1000) == 0
    assert time.monotonic() - t0 < 2 and h.aborted
    [row] = repos.outbox.due(10**9)
    assert row.attempts == 1                                            # counted as a failed attempt, retried later
