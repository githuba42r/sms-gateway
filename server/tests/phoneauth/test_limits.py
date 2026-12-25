"""Rate limits, resend rules, fatigue caps and the suspension (spec D9, D10)."""
import logging

from smsgw import phoneauth
from smsgw.mail import FakeMailer

from .conftest import EMAIL, PhoneWorld


def test_start_is_limited_per_ip(pw):
    codes = []
    for i in range(11):
        codes.append(pw.browser().start(f"x{i}@example.com").status_code)
    assert codes[:10] == [200] * 10 and codes[10] == 429
    r = pw.browser().start("y@example.com")
    assert r.json == {"error": "rate_limited"} and int(r.headers["Retry-After"]) >= 1
    pw.clock.t += 61
    assert pw.browser().start("y@example.com").status_code == 200


def test_start_is_limited_per_identifier_whatever_its_spelling(pw):
    pw.pa.set_account_mobile(pw.acct, "+61412345678")
    spellings = ["+61412345678", "0412 345 678", "0412345678", "+61 412 345 678", "(04) 1234 5678"]
    for s in spellings:
        assert pw.browser().start(s).status_code == 200, s
        pw.clock.t += 7
    assert pw.browser().start("0412-345-678").status_code == 429
    assert pw.browser().start(EMAIL).status_code == 200            # another identifier, another bucket
    pw.clock.t += 900
    assert pw.browser().start("0412345678").status_code == 200


def test_status_poll_limit_per_request(pw):
    b = pw.browser()
    b.start()
    codes = [b.status().status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429


def test_server_wide_pending_cap(pw, monkeypatch):
    monkeypatch.setattr(phoneauth, "MAX_PENDING", 2)
    assert pw.browser().start("a@example.com").status_code == 200
    assert pw.browser().start("b@example.com").status_code == 200
    r = pw.browser().start("c@example.com")
    assert r.status_code == 429 and r.json == {"error": "rate_limited"}


def test_resend_cooldown_new_push_id_same_state_and_max_three(pw):
    b = pw.browser()
    b.start()
    first = pw.phone.last_auth()
    r = b.resend()
    assert r.status_code == 429 and int(r.headers["Retry-After"]) == 30
    pw.clock.t += 30
    assert b.status().json["resend_in"] == 0
    assert b.resend().json == {"resend_in": 30}
    second = pw.phone.last_auth()
    assert second["push_id"] != first["push_id"] and second["st"] == first["st"] and second["rid"] == first["rid"]
    assert second["challenge_key"] != first["challenge_key"]
    pw.clock.t += 30
    assert b.resend().status_code == 200
    pw.clock.t += 30
    assert b.resend().status_code == 429                              # 3 rings per request
    assert pw.phone.decide(first).json == {"status": "approved"}      # any ring of the request decides it
    assert b.resend().status_code == 409 and b.resend().json == {"error": "not_pending"}


def test_resend_of_a_phantom_answers_the_same(pw):
    b = pw.browser()
    b.start("ghost@example.com")
    assert b.resend().status_code == 429
    pw.clock.t += 30
    assert b.resend().json == {"resend_in": 30}


def test_ring_cap_ten_per_hour(pw):
    n = 0
    for i in range(12):
        ident = EMAIL if i % 2 == 0 else "0400000009"
        r = pw.browser().start(ident)
        assert r.status_code == 200
        n += pw.ns.repos.login_requests.get(r.json["request_id"]).account_id is not None
        pw.clock.t += 100                                             # 12 starts in 20 min: under the per-identifier limit
    assert n == 10
    pw.clock.t += 3600
    r = pw.browser().start(EMAIL)
    assert pw.ns.repos.login_requests.get(r.json["request_id"]).account_id is not None


def test_three_refusals_suspend_for_an_hour_with_audit_and_email(tmp_path):
    mailer = FakeMailer()
    w = PhoneWorld(tmp_path, mailer=mailer, smtp_host="relay.example.net", smtp_from="g@example.net", smtp_security="none")
    for i in range(3):
        b = w.browser()
        b.start()
        ring = w.phone.last_auth()
        kind = [dict(decision="deny", reason="not_me", uv=False), dict(number=10 if ring["n"] != 10 else 11),
                dict(decision="deny", uv=False)][i]
        assert w.phone.decide(ring, **kind).json == {"status": "denied"}
        w.clock.t += 60
    acct = w.ns.repos.accounts.get(w.acct.id)
    assert acct.phone_auth_suspended_until == int(w.clock.t) - 60 + 3600
    assert len(w.audit("auth.phone.suspended")) == 1
    w.ns.services.mail.deliver_due(w.clock.t)
    assert any("paused" in m["subject"] for m in mailer.to(EMAIL))
    # suspended: phantom, no ring; password sign-in unaffected
    w.fcm.calls.clear()
    r = w.browser().start()
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is None
    w.wait()
    assert w.phone.bells("auth") == []
    assert w.app.test_client().post("/api/v1/auth/login", json={"username": "alice", "password": "correct horse battery"}
                                    ).status_code == 200
    w.clock.t += 3601
    r = w.browser().start()
    assert w.ns.repos.login_requests.get(r.json["request_id"]).account_id is not None


def test_decision_rate_limit_per_device(pw):
    b = pw.browser()
    b.start()
    ring = pw.phone.last_auth()
    codes = [pw.phone.decide(ring, state="A" * 22).status_code for _ in range(31)]
    assert codes[:30] == [422] * 30 and codes[30] == 429


def test_complete_limit_per_ip(pw):
    b = pw.browser()
    b.start()
    codes = [b.complete().status_code for _ in range(11)]
    assert codes[:10] == [409] * 10 and codes[10] == 429


def test_logs_hold_no_pii(pw, caplog):
    caplog.set_level(logging.DEBUG)
    pw.pa.set_account_mobile(pw.acct, "+61412345678")
    b = pw.browser()
    b.start("0412 345 678")
    ring = pw.phone.last_auth()
    pw.phone.decide(ring)
    b.complete()
    text = caplog.text
    for secret in (EMAIL, "412345678", ring["st"], b.secret, b.rid, str(ring["challenge_key"])):
        assert secret not in text, secret
    assert b.rid[:8] in text                                          # ids are truncated to 8 characters
