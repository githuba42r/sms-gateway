"""Forgotten password by email (spec 2026-12-26-google-account-linking-design.md §7.2): request, the emailed link page and
completion, for users and administrators; no account oracle; TOTP-protected; every session ends."""
import logging
import re
from types import SimpleNamespace

import pytest

from e2e_helpers import admin_session, google_link, make_app
from jobs.conftest import Clock
from smsgw import totp
from smsgw.identity import hash_password
from smsgw.mail import FakeMailer

PW = "correct horse battery"
NEW = "a brand new password"
LINK = re.compile(r"https://sms\.example\.com/password-reset/([A-Za-z0-9_-]+)")
REQ = "/api/v1/auth/password-reset/request"
DONE = "/api/v1/auth/password-reset/complete"


def build(tmp_path, *, smtp=True, **settings):
    tmp_path.mkdir(parents=True, exist_ok=True)
    clock, fm = Clock(), (FakeMailer() if smtp else None)
    app, *_ = make_app(tmp_path, clock, mailer=fm, settings=settings)
    admin = app.test_client()
    csrf = admin_session(admin)
    ns = app.extensions["smsgw"]
    w = SimpleNamespace(app=app, clock=clock, fm=fm, admin=admin, csrf=csrf, ns=ns, repos=ns.repos,
                        deliver=lambda: ns.services.mail.deliver_due(clock.t))
    return w


def add_user(w, username="alice", email="alice@example.com", verified=True, password=PW, **kw):
    a = w.repos.accounts.create(username, role=kw.pop("role", "user"), status=kw.pop("status", "active"),
                                password_hash=hash_password(password, 1000) if password else None,
                                now=1000, email=email, email_verified=verified, **kw)
    return a


def enable_totp(w, account_id, secret):
    """Two-factor on for an account with a verified email: the confirm route would wait for an emailed link (ownchanges.py), so
    this switches it on through the service. Returns the recovery codes."""
    step = totp.verify(secret, totp.code_at(secret, w.clock.t), w.clock.t)
    return w.ns.services.twofactor.activate(w.repos.accounts.get(account_id), step)


def login(w, username="alice", password=PW):
    c = w.app.test_client()
    return c, c.post("/api/v1/auth/login", json={"username": username, "password": password})


def request_reset(w, identifier, client=None):
    return (client or w.app.test_client()).post(REQ, json={"identifier": identifier})


def reset_links(w, to):
    w.deliver()
    return [m for m in LINK.findall("\n".join(x["text"] for x in w.fm.to(to)))]


def last_link(w, to="alice@example.com"):
    links = reset_links(w, to)
    assert links, "no reset link mailed"
    return links[-1]


def complete(w, tok, password=NEW, confirm=None, client=None, **extra):
    body = {"token": tok, "new_password": password, "confirm_password": password if confirm is None else confirm}
    body.update(extra)
    return (client or w.app.test_client()).post(DONE, json=body)


# ---------------- request ----------------
def test_request_by_username_or_email_mails_a_link(tmp_path):
    w = build(tmp_path)
    add_user(w)
    r = request_reset(w, "alice")
    assert r.status_code == 200 and r.json["ok"] is True and "30 minutes" in r.json["message"]
    assert len(reset_links(w, "alice@example.com")) == 1
    assert request_reset(w, "  ALICE@Example.com ").status_code == 200        # the address, any case
    assert len(reset_links(w, "alice@example.com")) == 2
    mail = w.fm.to("alice@example.com")[-1]
    assert "Reset your password" in mail["subject"] and "expires in 30 minutes" in mail["text"]


def test_request_answer_is_identical_for_every_case(tmp_path):
    """No account oracle: unknown, no email, unverified email, no password (Google-only), disabled, pending, SMTP off and the
    real thing all answer the same 200 with the same body."""
    w = build(tmp_path / "a")
    add_user(w)
    add_user(w, "noemail", email=None)
    add_user(w, "unverified", email="u@example.com", verified=False)
    add_user(w, "googly", email="g@example.com", password=None, google_link=google_link("uid-1"))
    add_user(w, "blocked", email="b@example.com", status="disabled")
    add_user(w, "waiting", email="p@example.com", status="pending")
    answers = {}
    for ident in ("alice", "nobody", "nobody@example.com", "noemail", "unverified", "googly", "g@example.com",
                  "blocked", "waiting"):
        r = request_reset(w, ident)
        answers[ident] = (r.status_code, r.get_data(as_text=True))
    off = build(tmp_path / "b", smtp=False)
    add_user(off)
    r = request_reset(off, "alice")
    answers["smtp-off"] = (r.status_code, r.get_data(as_text=True))
    assert len(set(answers.values())) == 1 and answers["alice"][0] == 200, answers
    w.deliver()
    assert [m["to"] for m in w.fm.sent if LINK.search(m["text"])] == ["alice@example.com"]    # only the eligible account
    assert off.repos.outbox.due(10**9) == []


def test_google_only_account_gets_no_link(tmp_path):
    w = build(tmp_path)
    add_user(w, "googly", email="g@example.com", password=None, google_link=google_link("uid-1"))
    assert request_reset(w, "g@example.com").status_code == 200
    assert reset_links(w, "g@example.com") == []


def test_administrators_are_included(tmp_path):
    w = build(tmp_path)
    boss = w.repos.accounts.by_username("boss")
    w.repos.accounts.set_email(boss.id, "boss@example.com", verified=True)
    assert request_reset(w, "boss").status_code == 200
    tok = last_link(w, "boss@example.com")
    assert complete(w, tok).status_code == 200
    assert login(w, "boss", NEW)[1].status_code == 200
    assert login(w, "boss", PW)[1].status_code == 401


def test_request_validation_and_rate_limits(tmp_path):
    w = build(tmp_path)
    add_user(w)
    for bad in (None, "", "   ", 5, ["alice"], "x" * 255):
        r = w.app.test_client().post(REQ, json={"identifier": bad})
        assert r.status_code == 422 and r.json["error"] == "invalid", bad
    # per identifier: 3 an hour, case-insensitive
    codes = [request_reset(w, ident).status_code for ident in ("alice", "alice", "ALICE", "alice")]
    assert codes == [200, 200, 200, 429], codes
    # per IP: 10 an hour, whatever the identifier (6 invalid + 4 above so far)
    r = request_reset(w, "someone-else")
    assert r.status_code == 429 and r.json["error"] == "rate_limited" and r.headers["Retry-After"]


def test_identifier_limit_is_the_same_for_unknown_names(tmp_path):
    w = build(tmp_path)
    codes = [request_reset(w, "nobody").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429], codes


def test_per_account_cap_is_silent(tmp_path):
    """Username and email name the same account: at most 3 links an hour, without a different answer."""
    w = build(tmp_path)
    add_user(w)
    answers = {request_reset(w, ident).get_data(as_text=True)
               for ident in ("alice", "alice", "alice@example.com", "alice@example.com")}
    assert len(answers) == 1
    assert len(reset_links(w, "alice@example.com")) == 3


# ---------------- the link page ----------------
def test_link_page_does_nothing_and_is_public(tmp_path):
    w = build(tmp_path)
    add_user(w)
    request_reset(w, "alice")
    tok = last_link(w)
    page = w.app.test_client().get(f"/password-reset/{tok}")
    assert page.status_code == 200 and f'data-token="{tok}"'.encode() in page.data
    assert b'data-page="password-reset"' in page.data and page.headers["Referrer-Policy"] == "no-referrer"
    assert b'name="confirm_password"' in page.data and b'id="reset-code"' in page.data
    assert w.app.test_client().get("/password-reset/short").status_code == 404
    assert complete(w, tok).status_code == 200                          # still usable: the GET consumed nothing


# ---------------- complete ----------------
def test_complete_sets_the_password_and_ends_every_session(tmp_path, caplog):
    w = build(tmp_path)
    add_user(w)
    a, r = login(w)
    b, _ = login(w)
    assert r.status_code == 200 and b.get("/api/v1/auth/csrf").status_code == 200
    request_reset(w, "alice")
    tok = last_link(w)
    with caplog.at_level(logging.DEBUG):
        done = complete(w, tok, client=a)                               # from a browser that is signed in
    assert done.status_code == 200 and done.json == {"ok": True, "next": "/login"}
    for c in (a, b):
        assert c.get("/api/v1/auth/csrf").status_code == 401           # every session, this one too
    assert login(w)[1].status_code == 401 and login(w, password=NEW)[1].status_code == 200
    entry = [e for e in w.ns.services.audit.list(limit=20) if e["action"] == "account.password.reset"]
    assert len(entry) == 1 and entry[0]["detail"] == "via=email"
    assert tok not in caplog.text and NEW not in caplog.text and NEW not in entry[0]["detail"]
    w.deliver()
    assert any("password of your account was reset" in m["subject"] for m in w.fm.to("alice@example.com"))


def test_link_is_single_use_and_expires(tmp_path):
    w = build(tmp_path)
    add_user(w)
    request_reset(w, "alice")
    tok = last_link(w)
    assert complete(w, tok).status_code == 200
    again = complete(w, tok, password="yet another password")
    assert again.status_code == 400 and again.json["error"] == "invalid_or_expired"
    request_reset(w, "alice")
    tok2 = last_link(w)
    w.clock.t += 30 * 60 + 1
    assert complete(w, tok2).json["error"] == "invalid_or_expired"
    for bad in (None, "", "short", "A" * 43, 7):
        r = w.app.test_client().post(DONE, json={"token": bad, "new_password": NEW, "confirm_password": NEW})
        assert r.status_code == 400 and r.json["error"] == "invalid_or_expired", bad


def test_a_newer_link_or_a_password_or_email_change_kills_the_old_link(tmp_path):
    w = build(tmp_path)
    alice = add_user(w)
    request_reset(w, "alice")
    first = last_link(w)
    request_reset(w, "alice")
    second = last_link(w)
    assert complete(w, first).json["error"] == "invalid_or_expired"
    w.repos.accounts.set_password_hash(alice.id, hash_password("changed elsewhere", 1000))
    assert complete(w, second).json["error"] == "invalid_or_expired"
    request_reset(w, "alice")
    third = last_link(w)
    w.repos.accounts.set_email(alice.id, "new@example.com", verified=True)
    assert complete(w, third).json["error"] == "invalid_or_expired"


def test_account_no_longer_eligible_kills_the_link(tmp_path):
    w = build(tmp_path)
    alice = add_user(w)
    request_reset(w, "alice")
    tok = last_link(w)
    w.repos.accounts.set_status_if(alice.id, "active", "disabled")
    assert complete(w, tok).json["error"] == "invalid_or_expired"


def test_password_checks_leave_the_link_usable(tmp_path):
    w = build(tmp_path)
    add_user(w)
    request_reset(w, "alice")
    tok = last_link(w)
    r = complete(w, tok, password=NEW, confirm=NEW + "x")
    assert r.status_code == 422 and r.json["error"] == "password_mismatch"
    r = w.app.test_client().post(DONE, json={"token": tok, "new_password": NEW})            # confirmation is required
    assert r.status_code == 422 and r.json["error"] == "password_mismatch"
    r = complete(w, tok, password="short")
    assert r.status_code == 422 and r.json["error"] == "invalid_password" and r.json["detail"]
    assert complete(w, tok).status_code == 200


def test_two_factor_account_needs_the_code(tmp_path):
    w = build(tmp_path)
    alice = add_user(w)
    c, r = login(w)
    csrf = {"X-CSRF-Token": r.json["csrf_token"]}
    secret = c.post("/api/v1/account/totp/begin", headers=csrf).json["secret"]
    codes = enable_totp(w, alice.id, secret)
    w.clock.t += 30
    request_reset(w, "alice")
    tok = last_link(w)
    r = complete(w, tok)
    assert r.status_code == 401 and r.json["error"] == "totp_required"
    r = complete(w, tok, code="000000")
    assert r.status_code == 403 and r.json["error"] == "invalid_code"
    assert complete(w, tok, code=totp.code_at(secret, w.clock.t)).status_code == 200      # the wrong code did not burn it
    assert login(w, password=NEW)[1].json["totp_required"] is True                        # two-factor stays on
    # a recovery code works too (lost authenticator)
    w.clock.t += 30
    request_reset(w, "alice")
    tok = last_link(w)
    assert complete(w, tok, password="third password ok", recovery_code=codes[0]).status_code == 200


def test_two_factor_reset_shares_the_login_lockout(tmp_path):
    w = build(tmp_path)
    alice = add_user(w)
    c, r = login(w)
    csrf = {"X-CSRF-Token": r.json["csrf_token"]}
    secret = c.post("/api/v1/account/totp/begin", headers=csrf).json["secret"]
    enable_totp(w, alice.id, secret)
    w.clock.t += 30
    request_reset(w, "alice")
    tok = last_link(w)
    before = w.repos.accounts.get(alice.id).password_hash
    codes = [complete(w, tok, code="000000").status_code for _ in range(5)]
    assert codes == [403] * 5
    # locked: even the right code is refused now, and the link is still not consumed
    r = complete(w, tok, code=totp.code_at(secret, w.clock.t))
    assert r.status_code == 403 and r.json["error"] == "invalid_code"
    assert w.repos.accounts.get(alice.id).password_hash == before
    assert login(w)[1].status_code == 401                                                 # the password login is locked too


def test_setup_gate_blocks_both_routes(tmp_path):
    app, *_ = make_app(tmp_path, Clock(), mailer=FakeMailer())
    c = app.test_client()
    for path in (REQ, DONE):
        r = c.post(path, json={"identifier": "a", "token": "t" * 43})
        assert r.status_code == 409 and r.json == {"error": "setup_required"}
    assert c.get("/password-reset/" + "a" * 43).headers["Location"] == "/setup"


def test_routes_need_no_csrf_but_ignore_the_session(tmp_path):
    """Public, token-authenticated: a signed-in browser (no CSRF header) can still use them."""
    w = build(tmp_path)
    add_user(w)
    assert request_reset(w, "alice", client=w.admin).status_code == 200
    tok = last_link(w)
    assert complete(w, tok, client=w.admin).status_code == 200
    assert w.admin.get("/api/v1/auth/csrf").status_code == 200          # the admin's own session is not alice's


# ---------------- login page ----------------
def test_forgot_link_on_the_login_page_only_with_smtp(tmp_path):
    w = build(tmp_path / "a")
    html = w.app.test_client().get("/login").get_data(as_text=True)
    assert 'id="forgot-link"' in html and 'id="forgot-form"' in html
    off = build(tmp_path / "b", smtp=False)
    html = off.app.test_client().get("/login").get_data(as_text=True)
    assert 'id="forgot-link"' not in html and 'id="forgot-form"' not in html


# ---------------- account password change: confirmation ----------------
def test_account_password_change_checks_an_optional_confirmation(tmp_path):
    w = build(tmp_path)
    add_user(w, verified=False)                                             # a verified address would make the change wait for a link
    c, r = login(w)
    csrf = {"X-CSRF-Token": r.json["csrf_token"]}
    post = lambda body: c.post("/api/v1/account/password", headers=csrf, json=body)
    r = post({"current_password": PW, "new_password": NEW, "confirm_password": NEW + "x"})
    assert r.status_code == 422 and r.json["error"] == "password_mismatch"
    assert login(w)[1].status_code == 200                                   # nothing changed
    assert post({"current_password": PW, "new_password": NEW, "confirm_password": NEW}).json == {"ok": True}
    assert post({"current_password": NEW, "new_password": PW}).json == {"ok": True}      # still optional
