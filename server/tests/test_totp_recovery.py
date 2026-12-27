"""TOTP email recovery, email change and the security notification emails (Task 21)."""
import logging
import re
from types import SimpleNamespace

import pytest

from e2e_helpers import admin_session, make_app
from jobs.conftest import Clock
from smsgw import totp
from smsgw.mail import FakeMailer

PW = "correct horse battery"
LINK = re.compile(r"https://sms\.example\.com/(invite|verify-email|totp/recover)/([A-Za-z0-9_-]+)")
GENERIC = "If the account has a verified email address"


def build(tmp_path, *, smtp=True, email="boss@example.com", verified=True, **settings):
    tmp_path.mkdir(parents=True, exist_ok=True)
    clock, fm = Clock(), (FakeMailer() if smtp else None)
    app, *_ = make_app(tmp_path, clock, mailer=fm, settings=settings)
    admin = app.test_client()
    csrf = admin_session(admin)
    ns = app.extensions["smsgw"]
    boss = ns.repos.accounts.by_username("boss")
    b = admin.post("/api/v1/account/totp/begin", headers=csrf)
    secret = b.json["secret"]
    ok = admin.post("/api/v1/account/totp/confirm", headers=csrf, json={"code": totp.code_at(secret, clock.t)})
    assert ok.status_code == 200, ok.json                     # no verified email yet: set up at once (not waiting for a link)
    if email:                                                  # set afterwards: with it the setup would wait for an emailed link
        ns.repos.accounts.set_email(boss.id, email, verified=verified)
    clock.t += 30
    w = SimpleNamespace(app=app, clock=clock, fm=fm, admin=admin, csrf=csrf, ns=ns, repos=ns.repos, secret=secret,
                        codes=ok.json["recovery_codes"], boss_id=boss.id,
                        deliver=lambda: ns.services.mail.deliver_due(clock.t))
    return w


def half_login(w, client=None):
    c = client or w.app.test_client()
    r = c.post("/api/v1/auth/login", json={"username": "boss", "password": PW})
    assert r.status_code == 200 and r.json["totp_required"] is True, r.json
    return c, r.json["challenge"], r


def recovery_link(w, to="boss@example.com"):
    w.deliver()
    for m in reversed(w.fm.to(to)):
        found = LINK.search(m["text"])
        if found and found.group(1) == "totp/recover":
            return found.group(2)
    raise AssertionError("no recovery link mailed")


def request_recovery(c, challenge):
    return c.post("/api/v1/auth/login/totp/email-recovery", json={"challenge": challenge})


def boss(w):
    return w.repos.accounts.get(w.boss_id)


# ---------------- recovery ----------------
def test_totp_email_recovery_disables_totp_before_new_setup(tmp_path):
    w = build(tmp_path)
    c, ch, first = half_login(w)
    assert first.json["email_recovery"] is True
    r = request_recovery(c, ch)
    assert r.status_code == 202 and GENERIC in r.json["message"]
    tok = recovery_link(w)
    # the link page itself does nothing
    page = c.get(f"/totp/recover/{tok}")
    assert page.status_code == 200 and f'data-token="{tok}"'.encode() in page.data and b'data-page="totp-recover"' in page.data
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert boss(w).totp_enabled is True and c.get("/api/v1/auth/csrf").status_code == 401
    done = c.post("/api/v1/auth/totp/recover", json={"token": tok})
    assert done.status_code == 200 and done.json["next"] == "/account/security?setup=1" and done.json["csrf_token"]
    a = boss(w)
    assert (a.totp_enabled, a.totp_secret_enc, a.totp_last_step, a.recovery_hashes) == (False, None, None, None)
    assert c.get("/api/v1/auth/csrf").status_code == 200                     # signed in with a new session
    # TOTP is off BEFORE a new authenticator is set up; the old secret and recovery codes are dead
    assert w.app.test_client().post("/api/v1/auth/login", json={"username": "boss", "password": PW}).json.get("totp_required") is None
    csrf = {"X-CSRF-Token": done.json["csrf_token"]}
    sec = c.get("/api/v1/account/security")
    assert sec.json["totp_enabled"] is False and sec.json["pending"] is False
    b = c.post("/api/v1/account/totp/begin", headers=csrf)
    assert b.status_code == 200 and b.json["secret"] != w.secret
    w.deliver()
    assert any("reset by email recovery" in m["subject"] for m in w.fm.to("boss@example.com"))   # totp_recovered notice


def test_email_recovery_requires_password_step_and_verified_email(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    for bad in (None, "", "garbage", "a.b"):
        r = request_recovery(anon, bad)
        assert r.status_code == 401 and r.json["error"] == "invalid_challenge"
    w.deliver()
    assert not any(LINK.search(m["text"]) for m in w.fm.sent)                                    # nothing mailed
    # a challenge for another purpose / forged signature is no better
    _, ch, _ = half_login(w)
    assert request_recovery(anon, ch[:-3] + "AAA").status_code == 401
    # an expired challenge
    w.clock.t += 301
    assert request_recovery(anon, ch).json["error"] == "challenge_expired"
    # no verified email: accepted (generic) but nothing is sent and no token exists
    for n, kw in enumerate(({"email": None}, {"verified": False})):
        w2 = build(tmp_path / f"x{n}", **kw)
        c, ch, _ = half_login(w2)
        assert request_recovery(c, ch).status_code == 202
        w2.deliver()
        assert not any(LINK.search(m["text"]) for m in w2.fm.sent)


def test_email_recovery_generic_response_no_enumeration(tmp_path):
    answers = []
    for i, kw in enumerate(({}, {"email": None}, {"verified": False}, {"smtp": False})):
        w = build(tmp_path / f"n{i}", **kw)
        c, ch, first = half_login(w)
        r = request_recovery(c, ch)
        answers.append((r.status_code, r.get_data(as_text=True)))
    assert len(set(answers)) == 1 and answers[0][0] == 202


def test_no_smtp_means_recovery_codes_only(tmp_path):
    w = build(tmp_path, smtp=False, email="boss@example.com")
    c, ch, first = half_login(w)
    assert first.json["email_recovery"] is False                              # the UI says so plainly
    assert request_recovery(c, ch).status_code == 202                         # generic, but nothing is queued
    assert w.repos.outbox.due(10**9) == []
    # recovery codes still work at the second step
    r = c.post("/api/v1/auth/login/totp", json={"challenge": ch, "recovery_code": w.codes[0]})
    assert r.status_code == 200 and r.json["recovery_codes_remaining"] == 9


def test_email_recovery_rate_limited(tmp_path):
    w = build(tmp_path)
    c, ch, _ = half_login(w)
    codes = [request_recovery(c, ch).status_code for _ in range(4)]
    assert codes == [202, 202, 202, 429]                                      # 3/hour/account
    w.deliver()
    assert len([m for m in w.fm.to("boss@example.com") if "recovery" in m["subject"].lower()
                and LINK.search(m["text"])]) == 3
    # the limit is per account, whichever challenge is used, and it expires
    c2, ch2, _ = half_login(w)
    assert request_recovery(c2, ch2).status_code == 429
    w.clock.t += 3601
    c3, ch3, _ = half_login(w)
    assert request_recovery(c3, ch3).status_code == 202


def test_email_recovery_rate_limited_per_ip(tmp_path):
    w = build(tmp_path)
    c = w.app.test_client()
    codes = [request_recovery(c, "garbage").status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]


def test_recovery_link_single_use_and_30min_ttl(tmp_path):
    w = build(tmp_path)
    c, ch, _ = half_login(w)
    request_recovery(c, ch)
    tok = recovery_link(w)
    other = w.app.test_client()
    assert other.post("/api/v1/auth/totp/recover", json={"token": tok}).status_code == 200
    assert w.app.test_client().post("/api/v1/auth/totp/recover", json={"token": tok}).status_code == 400   # single use
    # TTL
    w2 = build(tmp_path / "ttl")
    c2, ch2, _ = half_login(w2)
    request_recovery(c2, ch2)
    tok2 = recovery_link(w2)
    w2.clock.t += 30 * 60 + 1
    assert w2.app.test_client().post("/api/v1/auth/totp/recover", json={"token": tok2}).status_code == 400
    assert boss(w2).totp_enabled is True
    # one live link per account: a new request kills the previous one
    w3 = build(tmp_path / "one")
    c3, ch3, _ = half_login(w3)
    request_recovery(c3, ch3)
    first = recovery_link(w3)
    request_recovery(c3, ch3)
    second = recovery_link(w3)
    assert first != second
    assert w3.app.test_client().post("/api/v1/auth/totp/recover", json={"token": first}).status_code == 400
    assert w3.app.test_client().post("/api/v1/auth/totp/recover", json={"token": second}).status_code == 200


def test_recovery_link_dies_when_the_password_changed_or_totp_was_already_off(tmp_path):
    w = build(tmp_path)
    c, ch, _ = half_login(w)
    request_recovery(c, ch)
    tok = recovery_link(w)
    from smsgw.identity import hash_password
    w.repos.accounts.set_password_hash(w.boss_id, hash_password("a brand new passphrase", 1000))    # e.g. CLI reset
    assert w.app.test_client().post("/api/v1/auth/totp/recover", json={"token": tok}).status_code == 400
    assert boss(w).totp_enabled is True
    w2 = build(tmp_path / "off")
    c2, ch2, _ = half_login(w2)
    request_recovery(c2, ch2)
    tok2 = recovery_link(w2)
    w2.repos.accounts.disable_totp(w2.boss_id)
    assert w2.app.test_client().post("/api/v1/auth/totp/recover", json={"token": tok2}).status_code == 400


def test_recover_endpoint_needs_no_csrf_and_is_token_only(tmp_path):
    w = build(tmp_path)
    c, ch, _ = half_login(w)
    request_recovery(c, ch)
    tok = recovery_link(w)
    r = w.admin.post("/api/v1/auth/totp/recover", json={"token": tok})        # a browser that already has a session
    assert r.status_code == 200
    assert w.app.test_client().post("/api/v1/auth/totp/recover", json={"token": "x" * 43}).status_code == 400
    assert w.app.test_client().post("/api/v1/auth/totp/recover", json={}).status_code == 400


# ---------------- admin action ----------------
def test_admin_disable_totp_action_is_audited_and_notifies(tmp_path, caplog):
    w = build(tmp_path)
    ns = w.ns
    ns.repos.accounts.set_email(w.boss_id, "boss@example.com", verified=True)
    other = w.repos.accounts.create("zed", status="active", email="zed@example.com", email_verified=True,
                                    password_hash="x", now=1)
    # enable TOTP for zed directly so the admin has something to disable
    ns.repos.accounts.begin_totp(other.id, ns.services.crypto.encrypt(b"JBSWY3DPEHPK3PXP", other.id.encode() + b":totp"))
    cur = ns.repos.accounts.get(other.id)
    assert ns.repos.accounts.enable_totp(other.id, expected_secret_enc=cur.totp_secret_enc, last_step=1, recovery_hashes="[]")
    caplog.set_level(logging.INFO, logger="smsgw.audit")
    assert w.admin.post(f"/api/v1/admin/users/{other.id}/disable-totp", json={}).status_code == 403          # CSRF
    r = w.admin.post(f"/api/v1/admin/users/{other.id}/disable-totp", headers=w.csrf, json={})
    assert r.status_code == 200 and r.json["was_enabled"] is True
    assert ns.repos.accounts.get(other.id).totp_enabled is False
    assert any(other.id in rec.getMessage() and w.boss_id in rec.getMessage() for rec in caplog.records)
    assert "zed@example.com" not in caplog.text
    w.deliver()
    assert any("disabled" in m["subject"].lower() for m in w.fm.to("zed@example.com"))
    assert w.admin.post("/api/v1/admin/users/nope/disable-totp", headers=w.csrf, json={}).status_code == 404
    anon = w.app.test_client()
    assert anon.post(f"/api/v1/admin/users/{other.id}/disable-totp", json={}).status_code in (401, 403)


# ---------------- notifications ----------------
def test_security_notifications_sent(tmp_path):
    w = build(tmp_path)
    w.deliver()
    subjects = lambda: [m["subject"] for m in w.fm.to("boss@example.com")]  # noqa: E731
    # (the fixture enrolled before an email address existed, so there is no totp_enabled mail to look for)
    off = w.admin.post("/api/v1/account/totp/disable", headers=w.csrf, json={})       # confirmed by an emailed link, no code
    assert off.status_code == 202
    w.deliver()
    tok = re.findall(r"/approve/([A-Za-z0-9_-]+)", "\n".join(m["text"] for m in w.fm.to("boss@example.com")))[-1]
    assert w.app.test_client().post("/api/v1/account/approve", json={"token": tok, "decision": "approve"}).status_code == 200
    w.deliver()
    assert any("disabled" in s for s in subjects())                           # totp_disabled
    # totp_recovered is covered by the recovery test; invitation_accepted by test_invites; email_changed below
    assert all(PW not in m["text"] and w.secret not in m["text"] for m in w.fm.sent)


# ---------------- email change ----------------
def change(w, new="New@Example.com", password=PW, code=None, client=None, csrf=None):
    body = {"new_email": new, "password": password}
    if code is not None:
        body["code"] = code
    return (client or w.admin).post("/api/v1/account/email", headers=csrf or w.csrf, json=body)


def verify_link(w, to):
    w.deliver()
    for m in reversed(w.fm.to(to)):
        found = LINK.search(m["text"])
        if found and found.group(1) == "verify-email":
            return found.group(2)
    raise AssertionError("no verification link")


def test_email_change_requires_reverification(tmp_path):
    w = build(tmp_path)
    w.clock.t += 30
    r = change(w, code=totp.code_at(w.secret, w.clock.t))
    assert r.status_code == 202, r.json
    assert boss(w).email == "boss@example.com"                                # nothing changed yet
    tok = verify_link(w, "New@Example.com")
    assert w.admin.get("/api/v1/account/email").json == {"email": "boss@example.com", "email_verified": True, "can_verify": True}
    anon = w.app.test_client()
    page = anon.get(f"/verify-email/{tok}")
    assert page.status_code == 200 and boss(w).email == "boss@example.com"    # the page has no effect either
    v = anon.post("/api/v1/auth/verify-email", json={"token": tok})
    assert v.status_code == 200 and v.json == {"email": "New@Example.com"}
    a = boss(w)
    assert (a.email, a.email_norm, a.email_verified) == ("New@Example.com", "new@example.com", True)
    assert anon.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400          # single use
    w.deliver()
    assert any("changed" in m["subject"].lower() for m in w.fm.to("boss@example.com"))            # old address told
    assert any("changed" in m["subject"].lower() for m in w.fm.to("new@example.com"))


def test_email_change_with_a_verified_address_needs_no_password_or_code(tmp_path):
    w = build(tmp_path)                                                       # verified email + SMTP: the new address's link is the proof
    assert change(w, password="wrong password!").status_code == 202


def test_email_change_needs_password_and_totp_and_is_generic_and_limited(tmp_path):
    w = build(tmp_path, verified=False)                                       # no verified address: the password (+ code) authorise it
    assert change(w, password="wrong password!").status_code == 403
    assert change(w).status_code == 403                                       # TOTP enabled and no code
    assert change(w, code="000000").status_code == 403
    assert change(w, new="not-an-email", code=totp.code_at(w.secret, w.clock.t)).status_code == 422
    w.deliver()
    assert not any(LINK.search(m["text"]) and LINK.search(m["text"]).group(1) == "verify-email" for m in w.fm.sent)
    # an address that belongs to someone else: the same answer, nothing sent
    w.repos.accounts.create("zed", status="active", email="zed@example.com", now=1)
    w.clock.t += 30
    r = change(w, new="ZED@example.com", code=totp.code_at(w.secret, w.clock.t))
    assert r.status_code == 202
    w.deliver()
    assert w.fm.to("zed@example.com") == []


def test_email_change_rate_limited_and_stale_token_loses_to_a_taken_address(tmp_path):
    w = build(tmp_path)
    codes = []
    for i in range(6):
        w.clock.t += 30
        codes.append(change(w, new=f"n{i}@example.com", code=totp.code_at(w.secret, w.clock.t)).status_code)
    assert codes[:5] == [202] * 5 and codes[5] == 429
    tok = verify_link(w, "n4@example.com")
    w.repos.accounts.create("zed", status="active", email="n4@example.com", now=1)       # taken in the meantime
    assert w.app.test_client().post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400
    assert boss(w).email == "boss@example.com"


def test_email_change_expires_and_older_request_is_replaced(tmp_path):
    w = build(tmp_path)
    w.clock.t += 30
    change(w, new="a@example.com", code=totp.code_at(w.secret, w.clock.t))
    first = verify_link(w, "a@example.com")
    w.clock.t += 30
    change(w, new="b@example.com", code=totp.code_at(w.secret, w.clock.t))
    second = verify_link(w, "b@example.com")
    anon = w.app.test_client()
    assert anon.post("/api/v1/auth/verify-email", json={"token": first}).status_code == 400
    w.clock.t += 8 * 3600 + 1
    assert anon.post("/api/v1/auth/verify-email", json={"token": second}).status_code == 400


def test_email_change_adds_a_first_email_and_needs_smtp(tmp_path):
    w = build(tmp_path, email=None)
    w.clock.t += 30
    assert w.admin.get("/api/v1/account/email").json == {"email": None, "email_verified": False, "can_verify": True}
    assert change(w, new="me@example.com", code=totp.code_at(w.secret, w.clock.t)).status_code == 202
    tok = verify_link(w, "me@example.com")
    assert w.app.test_client().post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 200
    assert boss(w).email == "me@example.com"
    w2 = build(tmp_path / "nosmtp", smtp=False, email=None)
    w2.clock.t += 30
    r = change(w2, new="me@example.com", code=totp.code_at(w2.secret, w2.clock.t))
    assert r.status_code == 409 and r.json["error"] == "smtp_not_configured"
    assert w2.admin.get("/api/v1/account/email").json["can_verify"] is False


def test_email_endpoints_need_a_session_and_csrf(tmp_path):
    w = build(tmp_path)
    anon = w.app.test_client()
    assert anon.get("/api/v1/account/email").status_code == 401
    assert anon.post("/api/v1/account/email", json={"new_email": "a@example.com", "password": PW}).status_code == 401
    assert w.admin.post("/api/v1/account/email", json={"new_email": "a@example.com", "password": PW}).status_code == 403   # CSRF
