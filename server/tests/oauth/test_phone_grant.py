"""The extension's phone grant (docs/superpowers/specs/2026-12-26-extension-oauth-design.md §9.1, §9.3): /oauth/phone/start ->
the phone approves (number matching, a signed decision) -> status -> complete gives a one-time authorization code (never a
token) -> /oauth/token with the sentinel redirect, the PKCE verifier and the key proof. Reuses the phone sign-in test world
(tests/phoneauth/conftest.py: a user with a ringable phone that opens the ``auth`` doorbell and signs decisions)."""
import json
import logging

import pytest

from smsgw import phoneauth, totp
from smsgw.db.repos import OAuthCode
from smsgw.oauth import PHONE_REDIRECT

from phoneauth.conftest import EMAIL, SIM, PhoneWorld
from .conftest import Ext

GRANT = {"error": "invalid_grant"}
LABEL = "Firefox on Linux"


class ExtPhone:
    """The extension's sign-in tab: its key, its PKCE pair, and the poll secret of its request."""

    def __init__(self, pw, ext=None):
        self.pw, self.ext = pw, ext or Ext(pw)
        self.c = pw.app.test_client()
        self.rid = self.secret = self.number = None

    def start_body(self, identifier=EMAIL, **over):
        b = {"client_id": "smsgw-extension", "identifier": identifier, "code_challenge": self.ext.challenge,
             "code_challenge_method": "S256", "key_thumbprint": self.ext.thumb, "label": LABEL}
        b.update(over)
        return {k: v for k, v in b.items() if v is not None}

    def start(self, identifier=EMAIL, **over):
        r = self.c.post("/oauth/phone/start", json=self.start_body(identifier, **over))
        if r.status_code == 200:
            self.rid, self.secret, self.number = r.json["request_id"], r.json["poll_secret"], r.json["number_to_match"]
        return r

    def h(self, secret=None):
        return {} if secret is False else {"X-Login-Secret": self.secret if secret is None else secret}

    def status(self, secret=None):
        return self.c.get(f"/oauth/phone/{self.rid}/status", headers=self.h(secret))

    def complete(self, body=None, secret=None):
        return self.c.post(f"/oauth/phone/{self.rid}/complete", json=body or {}, headers=self.h(secret))

    def redeem(self, code, **over):
        over.setdefault("redirect_uri", PHONE_REDIRECT)
        return self.ext.redeem(code, client=self.pw.app.test_client(), **over)


@pytest.fixture
def pw(tmp_path):
    return PhoneWorld(tmp_path)


@pytest.fixture
def xp(pw):
    return ExtPhone(pw)


def _approved_code(pw, xp, uv=True):
    assert xp.start().status_code == 200
    assert pw.phone.decide(uv=uv).json == {"status": "approved"}
    r = xp.complete()
    assert r.status_code == 200, r.json
    return r.json["code"]


def test_happy_path_code_then_token(pw, xp, caplog):
    caplog.set_level(logging.DEBUG)
    web = pw.browser().start("someone@example.com").json             # the web start answer, for the shape
    r = xp.start()
    assert r.status_code == 200, r.json
    assert set(r.json) == set(web) == {"request_id", "number_to_match", "expires_in", "poll_secret", "poll_interval_ms"}
    assert len(r.json["request_id"]) == 22 and len(r.json["poll_secret"]) == 43 and r.json["expires_in"] == 120
    assert not any(c.startswith(("__Host-smsgw_plogin", "smsgw_plogin")) for c in r.headers.getlist("Set-Cookie"))
    assert xp.status().json == {"status": "pending", "expires_in": 120, "resend_in": 30}
    ring = pw.phone.last_auth()
    assert ring["rid"] == xp.rid and ring["n"] == xp.number and ring["m"] == SIM
    view = pw.phone.dev.get(f"/api/v1/device/auth/{xp.rid}").json
    assert view["client"] == "extension" and view["label"] == LABEL      # what the Android app shows as "Browser extension (...)"
    assert pw.phone.decide(ring).json == {"status": "approved"}
    assert xp.status().json["status"] == "approved"
    tokens_before = len(pw.ns.repos.tokens.list_for_account(pw.acct.id))
    r = xp.complete()
    assert r.status_code == 200 and set(r.json) == {"code", "expires_in"} and r.json["expires_in"] == 60
    assert len(r.json["code"]) == 43 and "access_token" not in r.get_data(as_text=True)
    assert len(pw.ns.repos.tokens.list_for_account(pw.acct.id)) == tokens_before       # no token in complete
    with xp.c.session_transaction() as s:
        assert "account_id" not in s                                                     # and no session
    assert xp.status().json["status"] == "completed"
    assert xp.complete().status_code == 409                                              # single use
    code = r.json["code"]
    t = xp.redeem(code)
    assert t.status_code == 200, t.json
    assert t.json["label"] == f"Browser extension ({LABEL})" and t.json["scope"] == "read send"
    assert t.json["token_type"] == "key-bound" and t.json["key_thumbprint"] == xp.ext.thumb
    row = pw.ns.repos.tokens.get(t.json["token_id"])
    assert row.kind == "extension" and row.bound_key == xp.ext.pub and row.account_id == pw.acct.id
    acts = {e.action: e for e in pw.ns.repos.audit.list(limit=200)}
    assert {"oauth.phone.start", "oauth.phone.approve", "oauth.phone.complete", "oauth.token.issue", "token.bound"} <= set(acts)
    assert "auth.phone.approve" not in acts and "auth.phone.complete" not in acts
    assert acts["oauth.phone.start"].target_id == xp.rid[:8] and acts["oauth.phone.approve"].target_id == xp.rid[:8]
    assert acts["oauth.token.issue"].detail == f"key={xp.ext.thumb[:8]} via=phone"
    dump = json.dumps([e.__dict__ for e in pw.ns.repos.audit.list(limit=200)], default=str) + caplog.text
    for secret in (EMAIL, SIM, SIM[1:], code, xp.secret, xp.rid, ring["st"], t.json["access_token"], xp.ext.verifier,
                   xp.ext.pub, xp.ext.challenge):
        assert secret not in dump, secret


def test_phantom_answers_like_a_real_request(pw):
    pw.ns.repos.accounts.create("adm2", role="admin", status="active", password_hash="x", email="adm2@example.com",
                                now=1000)
    real, phantom, admin = ExtPhone(pw), ExtPhone(pw), ExtPhone(pw)
    r1, r2, r3 = real.start(), phantom.start("nobody@example.com"), admin.start("adm2@example.com")
    for r in (r1, r2, r3):
        assert r.status_code == 200
        assert {k: (type(v), len(v) if isinstance(v, str) else None) for k, v in r.json.items()} == \
            {k: (type(v), len(v) if isinstance(v, str) else None) for k, v in r1.json.items()}
        assert r.json["expires_in"] == 120 and r.json["poll_interval_ms"] == 2000
    assert phantom.status().json == {"status": "pending", "expires_in": 120, "resend_in": 30}
    assert phantom.complete().status_code == 409
    pw.wait()
    assert [b["rid"] for b in pw.phone.bells("auth")] == [real.rid]        # only the real request rang
    starts = [e for e in pw.ns.repos.audit.list(limit=200) if e.action == "oauth.phone.start"]
    assert len(starts) == 3 and {e.target_id for e in starts} == {x.rid[:8] for x in (real, phantom, admin)}
    pw.clock.t += 121
    assert phantom.status().json["status"] == "expired" and phantom.complete().status_code == 410


def test_mobile_identifier_works(pw, xp):
    assert xp.start("0400 000 009").status_code == 200
    ring = pw.phone.last_auth()
    assert ring["m"] == SIM and pw.phone.decide(ring).json == {"status": "approved"}
    assert set(xp.complete().json) == {"code", "expires_in"}


def test_totp_account_uv_false_asks_for_the_code(pw, xp):
    secret, _ = pw.enable_totp()
    assert xp.start().status_code == 200
    pw.phone.decide(uv=False)
    r = xp.complete()
    assert r.status_code == 200 and r.json["totp_required"] is True and r.json["challenge"] and "code" not in r.json
    assert xp.status().json["status"] == "awaiting_code"
    wrong = "000000" if totp.code_at(secret, pw.clock.t) != "000000" else "111111"
    r = xp.complete({"code": wrong})
    assert r.status_code == 401 and r.json == {"error": "invalid credentials"}
    pw.clock.t += 30
    r = xp.complete({"code": totp.code_at(secret, pw.clock.t)})
    assert r.status_code == 200 and set(r.json) == {"code", "expires_in"}
    assert xp.redeem(r.json["code"]).status_code == 200


def test_totp_account_uv_true_skips_the_code(pw, xp):
    pw.enable_totp()
    code = _approved_code(pw, xp, uv=True)
    assert xp.redeem(code).status_code == 200


def test_recovery_code_reports_what_is_left(pw, xp):
    _, codes = pw.enable_totp()
    xp.start()
    pw.phone.decide(uv=False)
    assert xp.complete().json["totp_required"]
    r = xp.complete({"recovery_code": codes[0]})
    assert r.status_code == 200 and r.json["code"] and r.json["recovery_codes_remaining"] == len(codes) - 1


@pytest.mark.parametrize("reason", ["declined", "not_me"])
def test_deny(pw, xp, reason):
    xp.start()
    assert pw.phone.decide(decision="deny", reason=reason, uv=False).json == {"status": "denied"}
    assert xp.status().json["status"] == "denied"
    r = xp.complete()
    assert r.status_code == 409 and r.json == {"error": "not_approved"}
    denies = [e for e in pw.ns.repos.audit.list(limit=200) if e.action == "oauth.phone.deny"]
    assert denies and denies[0].target_id == xp.rid[:8] and "auth.phone.deny" not in {e.action for e in pw.ns.repos.audit.list()}


def test_wrong_number_is_a_refusal(pw, xp):
    xp.start()
    ring = pw.phone.last_auth()
    assert pw.phone.decide(ring, number=10 if ring["n"] != 10 else 11).json == {"status": "denied"}
    assert xp.complete().status_code == 409


def test_expiry(pw, xp):
    xp.start()
    pw.clock.t += 121
    assert xp.status().json["status"] == "expired"
    assert xp.complete().status_code == 410
    xp2 = ExtPhone(pw)
    xp2.start()
    pw.phone.decide()
    pw.clock.t += 61                                                          # complete must follow the approval within 60 s
    assert xp2.complete().status_code == 410


def test_secret_required_and_wrong_secret(pw, xp):
    xp.start()
    pw.phone.decide()
    for s in (False, "", "x" * 43, ExtPhone(pw).start("other@example.com").json["poll_secret"]):
        assert xp.status(secret=s).status_code == 404, s
        r = xp.complete(secret=s)
        assert r.status_code == 404 and r.json == {"error": "not_found"}, s
    r = xp.c.get(f"/oauth/phone/{xp.rid}/status?secret={xp.secret}")       # a query-string copy is ignored
    assert r.status_code == 404
    assert xp.c.get("/oauth/phone/" + "A" * 40 + "/status", headers=xp.h()).status_code == 404
    assert set(xp.complete().json) == {"code", "expires_in"}                  # nothing above spent the request


def test_complete_requires_json(pw, xp):
    xp.start()
    pw.phone.decide()
    r = xp.c.post(f"/oauth/phone/{xp.rid}/complete", data="{}", headers=xp.h())
    assert r.status_code == 415


def test_requests_do_not_cross_between_web_and_extension(pw, xp):
    xp.start()
    pw.phone.decide()
    web = pw.browser()
    h = {"X-Login-Secret": xp.secret}
    assert web.c.get(f"/api/v1/auth/phone/{xp.rid}/status", headers=h).status_code == 404
    assert web.c.post(f"/api/v1/auth/phone/{xp.rid}/complete", json={}, headers=h).status_code == 404
    assert web.c.post(f"/api/v1/auth/phone/{xp.rid}/cancel", headers=h).status_code == 404
    assert web.c.post(f"/api/v1/auth/phone/{xp.rid}/resend", headers=h).status_code == 404
    with web.c.session_transaction() as s:
        assert "account_id" not in s
    assert set(xp.complete().json) == {"code", "expires_in"}
    b = pw.browser()
    b.start("bob-not-here@example.com")
    b2 = pw.browser()
    b2.start()
    pw.phone.decide()
    hh = {"X-Login-Secret": b2.secret}
    assert xp.c.get(f"/oauth/phone/{b2.rid}/status", headers=hh).status_code == 404
    assert b2.c.post(f"/oauth/phone/{b2.rid}/complete", json={}, headers=hh).status_code == 404
    assert b2.complete().json["account"]["username"] == "alice"


def test_web_start_still_refuses_extension_and_oauth_clients(pw):
    for client in ("extension", "oauth"):
        r = pw.app.test_client().post("/api/v1/auth/phone/start", json={"identifier": EMAIL, "client": client})
        assert r.status_code == 422 and r.json == {"error": "bad_client"}


@pytest.mark.parametrize("over,status,err", [
    ({"client_id": "other"}, 401, "invalid_client"),
    ({"client_id": None}, 401, "invalid_client"),
    ({"code_challenge_method": "plain"}, 400, "invalid_request"),
    ({"code_challenge_method": None}, 400, "invalid_request"),
    ({"code_challenge": "A" * 42}, 400, "invalid_request"),
    ({"code_challenge": "A" * 42 + "="}, 400, "invalid_request"),
    ({"code_challenge": None}, 400, "invalid_request"),
    ({"key_thumbprint": "A" * 44}, 400, "invalid_request"),
    ({"key_thumbprint": 5}, 400, "invalid_request"),
    ({"label": ""}, 400, "invalid_request"),
    ({"label": "x" * 41}, 400, "invalid_request"),
    ({"label": "<b>"}, 400, "invalid_request"),
    ({"label": 7}, 400, "invalid_request"),
    ({"identifier": "not a number"}, 422, "invalid_identifier"),
    ({"identifier": None}, 422, "invalid_identifier"),
])
def test_start_validation(pw, xp, over, status, err):
    r = xp.start(**over) if "identifier" not in over else \
        xp.c.post("/oauth/phone/start", json={**xp.start_body(), **{k: v for k, v in over.items()}})
    assert r.status_code == status and r.json == {"error": err}
    pw.wait()
    assert pw.phone.bells("auth") == []


def test_label_is_optional(pw, xp):
    assert xp.start(label=None).status_code == 200
    pw.phone.decide()
    t = xp.redeem(xp.complete().json["code"])
    assert t.json["label"] == "Browser extension"


def test_disabled_and_setup_required(tmp_path):
    w = PhoneWorld(tmp_path, phone_signin_enabled=False)
    x = ExtPhone(w)
    r = x.start()
    assert r.status_code == 404 and r.json == {"error": "phone_signin_disabled"}
    x.rid, x.secret = "A" * 22, "s"
    assert x.status().json == {"error": "phone_signin_disabled"} and x.complete().status_code == 404


def test_start_rate_limits_are_shared_with_web(pw):
    codes = [ExtPhone(pw).start(f"x{i}@example.com").status_code for i in range(5)]
    codes += [pw.browser().start(f"y{i}@example.com").status_code for i in range(5)]
    assert codes == [200] * 10
    r = ExtPhone(pw).start("z@example.com")
    assert r.status_code == 429 and r.json == {"error": "rate_limited"} and int(r.headers["Retry-After"]) >= 1
    pw.clock.t += 61
    for i in range(3):                                          # 5 per 15 min per identifier, across both kinds
        assert pw.browser().start(EMAIL).status_code == 200
        pw.clock.t += 7
    assert ExtPhone(pw).start(EMAIL).status_code == 200
    pw.clock.t += 7
    assert ExtPhone(pw).start(EMAIL).status_code == 200
    pw.clock.t += 7
    assert ExtPhone(pw).start(EMAIL).status_code == 429


def test_status_and_complete_limits(pw, xp):
    xp.start()
    codes = [xp.status().status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    codes = [xp.complete().status_code for _ in range(11)]
    assert codes[:10] == [409] * 10 and codes[10] == 429


def test_hourly_ring_cap_makes_starts_phantoms(pw, monkeypatch):
    monkeypatch.setattr(phoneauth, "RING_CAP_PER_HOUR", 1)
    a = ExtPhone(pw)
    a.start()
    pw.clock.t += 7
    b = ExtPhone(pw)
    assert b.start().status_code == 200
    pw.wait()
    assert [x["rid"] for x in pw.phone.bells("auth")] == [a.rid]
    assert pw.ns.repos.login_requests.get(b.rid).account_id is None


def test_code_redeems_only_with_the_sentinel_verifier_and_key(pw, xp, monkeypatch):
    from phoneauth.conftest import AllowAll
    from .conftest import REDIRECT
    monkeypatch.setattr(pw.ns.services, "limiter", AllowAll())          # many starts of one identifier (the limits: above)
    code = _approved_code(pw, xp)
    assert xp.redeem(code, redirect_uri=REDIRECT).json == GRANT                # a browser redirect: refused, and burnt
    assert xp.redeem(code).json == GRANT
    for over in ({"redirect_uri": PHONE_REDIRECT + "x"}, {"redirect_uri": "URN:smsgw:phone"},
                 {"code_verifier": Ext(pw).verifier}, {"code_verifier": xp.ext.challenge}):
        x = ExtPhone(pw)
        assert x.redeem(_approved_code(pw, x), **over).json == GRANT, over
        pw.clock.t += 7
    x = ExtPhone(pw)
    other = Ext(pw)
    assert x.redeem(_approved_code(pw, x), public_key=other.pub, signer=other).json == GRANT   # another key, its own proof
    pw.clock.t += 7
    x = ExtPhone(pw)
    assert x.redeem(_approved_code(pw, x), signer=Ext(pw)).json == GRANT                    # a proof by another key
    pw.clock.t += 7
    x = ExtPhone(pw)
    c = _approved_code(pw, x)
    r = x.redeem(c)
    assert r.status_code == 200
    assert x.redeem(c).json == GRANT                                             # reuse revokes the token
    assert pw.ns.repos.tokens.get(r.json["token_id"]).revoked is True


def test_a_browser_redirect_code_never_redeems_with_the_sentinel(pw, xp):
    import hashlib
    from .conftest import REDIRECT
    code = "B" * 43
    pw.ns.repos.oauth_codes.create(OAuthCode(
        id="c" * 32, code_hash=hashlib.sha256(code.encode()).hexdigest(), account_id=pw.acct.id,
        code_challenge=xp.ext.challenge, key_thumbprint=xp.ext.thumb, redirect_uri=REDIRECT, scopes="read send",
        expires_ts=int(pw.clock.t) + 60, created_ts=int(pw.clock.t)))
    assert xp.redeem(code).json == GRANT                                          # sentinel vs the stored browser redirect


def test_expired_code(pw, xp):
    code = _approved_code(pw, xp)
    pw.clock.t += 61
    assert xp.redeem(code).json == GRANT


def test_cancel(pw, xp):
    xp.start()
    pw.wait()
    r = xp.c.post(f"/oauth/phone/{xp.rid}/cancel", headers=xp.h())
    assert r.status_code == 200 and r.json == {"ok": True}
    assert xp.c.post(f"/oauth/phone/{xp.rid}/cancel", headers=xp.h()).json == {"ok": True}       # idempotent
    assert xp.status().json["status"] == "cancelled"
    assert pw.phone.decide(pw.phone.last_auth()).status_code == 409
    pw.wait()
    assert pw.phone.bells("auth_resolved")[-1]["rid"] == xp.rid
    assert xp.c.post(f"/oauth/phone/{xp.rid}/cancel", headers=xp.h("x" * 43)).status_code == 404
    web = pw.browser()
    web.start()
    assert xp.c.post(f"/oauth/phone/{web.rid}/cancel", headers={"X-Login-Secret": web.secret}).status_code == 404
    assert web.status().json["status"] == "pending"


def test_a_new_start_supersedes_the_older_request(pw):
    """The extension's Resend is a new start with the same identifier and key: the older request is superseded and its phone
    notification withdrawn, exactly as for the web flow."""
    ext = Ext(pw)
    first, second = ExtPhone(pw, ext), ExtPhone(pw, ext)
    first.start()
    ring1 = pw.phone.last_auth()
    pw.clock.t += 30
    second.start()
    ring2 = pw.phone.last_auth()
    assert ring1["rid"] == first.rid and ring2["rid"] == second.rid and ring1["st"] != ring2["st"]
    assert first.status().json["status"] == "superseded"
    assert first.complete().status_code == 409
    assert pw.phone.decide(ring1).status_code == 409
    pw.wait()
    assert any(b["rid"] == first.rid for b in pw.phone.bells("auth_resolved"))
    assert pw.phone.decide(ring2).json == {"status": "approved"}
    assert second.redeem(second.complete().json["code"]).status_code == 200
    # a phantom identifier supersedes the same way (nothing to tell apart)
    p1, p2 = ExtPhone(pw), ExtPhone(pw)
    p1.start("nobody@example.com")
    p2.start("nobody@example.com")
    assert p1.status().json["status"] == "superseded" and p2.status().json["status"] == "pending"


def test_email_recovery_from_the_totp_step(tmp_path):
    """'Lost your authenticator?': the web login's email-recovery route accepts the challenge of the extension's totp answer; once
    the emailed link has turned two-factor off, complete gives the code without asking again."""
    import re
    from smsgw.mail import FakeMailer
    mailer = FakeMailer()
    w = PhoneWorld(tmp_path, mailer=mailer, smtp_host="relay.example.net", smtp_from="g@example.net", smtp_security="none")
    w.enable_totp()
    x = ExtPhone(w)
    x.start()
    w.phone.decide(uv=False)
    r = x.complete()
    assert r.json["totp_required"] is True and r.json["email_recovery"] is True and r.json["challenge"]
    rr = w.app.test_client().post("/api/v1/auth/login/totp/email-recovery", json={"challenge": r.json["challenge"]})
    assert rr.status_code == 202, rr.json
    w.ns.services.mail.deliver_due(w.clock.t)
    link = [m for m in mailer.to(EMAIL) if "totp/recover/" in m["text"]]
    assert link
    tok = re.search(r"/totp/recover/([A-Za-z0-9_-]+)", link[-1]["text"]).group(1)
    assert x.complete().json["totp_required"] is True                     # still on: the code is asked again
    done = w.app.test_client().post("/api/v1/auth/totp/recover", json={"token": tok})
    assert done.status_code == 200, done.json
    assert w.ns.repos.accounts.get(w.acct.id).totp_enabled is False
    r = x.complete()
    assert r.status_code == 200 and set(r.json) == {"code", "expires_in"}, r.json
    assert x.redeem(r.json["code"]).status_code == 200


def test_alice_cannot_touch_bobs_extension_request(pw):
    """Cross-account IDOR for the /oauth/phone/<id> routes: Alice (session, API token, her own extension request and secret)
    uses Bob's request id; every call is 404/409/429, nothing leaks, Bob's request still completes."""
    bob_c, _, bob_phone = pw.user("bob", "bob@example.com")
    bob = ExtPhone(pw)
    bob.start("bob@example.com")
    bob_ring = bob_phone.last_auth()
    mine = ExtPhone(pw)
    mine.start(EMAIL)
    tok = pw.user_client.post("/api/v1/tokens", headers=pw.user_csrf, json={"scopes": ["read", "send"]}).json["token"]
    leaks = [bob_ring["st"], bob.secret, "bob@example.com"]
    calls = []
    for c, extra in ((pw.user_client, dict(pw.user_csrf)), (pw.app.test_client(), {"Authorization": "Bearer " + tok}),
                     (mine.c, {})):
        h = {**extra, "X-Login-Secret": mine.secret}
        calls += [c.get(f"/oauth/phone/{bob.rid}/status", headers=h),
                  c.post(f"/oauth/phone/{bob.rid}/cancel", headers=h),
                  c.post(f"/oauth/phone/{bob.rid}/complete", json={}, headers=h)]
    for r in calls:
        assert r.status_code in (403, 404, 409, 429), (r.request.path, r.status_code)
        for s in leaks:
            assert s not in r.get_data(as_text=True)
    assert pw.ns.repos.login_requests.get(bob.rid).status == "pending"
    assert bob_phone.decide(bob_ring).json == {"status": "approved"}
    r = mine.c.post(f"/oauth/phone/{bob.rid}/complete", json={}, headers={"X-Login-Secret": mine.secret})
    assert r.status_code == 404
    assert set(bob.complete().json) == {"code", "expires_in"}
