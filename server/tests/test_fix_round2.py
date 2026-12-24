"""Task 21 fix round 2: disabled vs rejected, displacement guards, Google-link token restore, connect timeout."""
import socket
import threading
import time

import pytest

from smsgw.db.repos import Conflict, Device
from smsgw.identity import FirebaseIdentity
from smsgw.mail import SmtpConfig, SmtpMailer
from test_invites import PW, build, invite, login, signup

DAY = 86400


def make_user(w, name="zed", email="zed@example.com"):
    a = w.repos.accounts.create(name, status="active", email=email, email_verified=True,
                                password_hash=__import__("smsgw.identity", fromlist=["x"]).hash_password(PW, 1000),
                                now=int(w.clock.t))
    return a


def test_rejecting_an_active_account_disables_it_and_approve_re_enables(tmp_path):
    w = build(tmp_path)
    a = make_user(w)
    c = w.app.test_client()
    assert login(c, "zed").status_code == 200
    r = w.admin.post(f"/api/v1/admin/accounts/{a.id}/reject", headers=w.csrf)
    assert r.status_code == 200
    assert w.repos.accounts.get(a.id).status == "disabled"
    bad = login(w.app.test_client(), "zed")
    assert bad.status_code == 401 and bad.json == {"error": "invalid credentials"}
    assert c.get("/api/v1/auth/csrf").status_code == 401                      # existing session dies too
    assert w.admin.post(f"/api/v1/admin/accounts/{a.id}/approve", headers=w.csrf).status_code == 200
    assert login(w.app.test_client(), "zed").status_code == 200
    assert w.repos.accounts.get(a.id).activated_ts is not None


def test_rejecting_a_never_active_account_is_rejected_and_last_admin_is_protected(tmp_path):
    w = build(tmp_path)
    p = w.repos.accounts.create("pend", status="pending", email="p@example.com", now=1)
    assert w.admin.post(f"/api/v1/admin/accounts/{p.id}/reject", headers=w.csrf).status_code == 200
    assert w.repos.accounts.get(p.id).status == "rejected"
    boss = w.repos.accounts.by_username("boss")
    assert w.admin.post(f"/api/v1/admin/accounts/{boss.id}/reject", headers=w.csrf).status_code == 409
    other = make_user(w, "adm", "adm@example.com")
    w.repos.accounts.set_role(other.id, "admin")
    assert w.admin.post(f"/api/v1/admin/accounts/{other.id}/reject", headers=w.csrf).status_code == 200
    assert w.repos.accounts.get(other.id).status == "disabled"


def test_disabled_account_with_data_survives_signup_invite_and_purge(tmp_path):
    w = build(tmp_path)
    a = make_user(w)
    w.repos.devices.create(Device(id="dev9", account_id=a.id, name="Pixel", created_ts=1))
    w.admin.post(f"/api/v1/admin/accounts/{a.id}/reject", headers=w.csrf)
    w.clock.t += 5 * DAY
    assert signup(w.app.test_client(), "squat", "ZED@example.com").status_code == 201      # generic answer
    assert w.repos.accounts.by_username("squat") is None
    assert invite(w, "ivy", "zed@example.com").status_code == 409
    w.ns.services.lifecycle.purge_unverified(w.clock.t)
    got = w.repos.accounts.get(a.id)
    assert got and got.status == "disabled" and got.email_norm == "zed@example.com"
    assert w.repos.devices.get("dev9") is not None


def test_never_active_rejected_squatter_is_displaced_but_one_with_a_device_is_not(tmp_path):
    w = build(tmp_path)
    sq = w.repos.accounts.create("sq", status="rejected", email="v@example.com", now=int(w.clock.t))
    used = w.repos.accounts.create("used", status="rejected", email="u@example.com", now=int(w.clock.t))
    w.repos.devices.create(Device(id="d1", account_id=used.id, name="P", created_ts=1))
    w.clock.t += DAY + 1
    anon = w.app.test_client()
    assert signup(anon, "n1", "v@example.com").status_code == 201
    assert w.repos.accounts.get(sq.id) is None and w.repos.accounts.by_username("n1")
    assert signup(anon, "n2", "u@example.com").status_code == 201
    assert w.repos.accounts.get(used.id) is not None and w.repos.accounts.by_username("n2") is None


# ---- Google link: a failed activation does not burn the invitation ----
class _FlakyAccounts:
    def __init__(self, inner):
        self._inner, self.fail = inner, True

    def __getattr__(self, n):
        return getattr(self._inner, n)

    def activate_invited(self, *a, **k):
        if self.fail:
            self.fail = False
            raise Conflict("uid taken")
        return self._inner.activate_invited(*a, **k)


def test_google_link_conflict_restores_the_invitation(repos):
    a = repos.accounts.create("ivy", status="invited", email="ivy@example.com", now=100)
    repos.account_tokens.issue(a.id, "invite", "h", expires_ts=10**12, now=100)
    flaky = _FlakyAccounts(repos.accounts)
    fb = FirebaseIdentity("p", flaky, signup_enabled=False, account_tokens=repos.account_tokens, now=lambda: 200,
                          verifier=lambda t, r, audience: {"aud": audience, "user_id": "g1", "email": "ivy@example.com",
                                                           "email_verified": True})
    assert fb.check({"id_token": "x"}) == (None, "signup_disabled")
    # the invitation is still usable: a second attempt links
    acct, reason = fb.check({"id_token": "x"})
    assert reason is None and acct.id == a.id


# ---- connect phase bounded ----
def test_connect_phase_is_bounded_by_the_deadline_timeout(monkeypatch):
    import smsgw.mail as m
    monkeypatch.setattr(m, "CONNECT_TIMEOUT_S", 0.5)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    held = []
    threading.Thread(target=lambda: held.append(srv.accept()), daemon=True).start()   # accepts, never sends a banner
    t0 = time.monotonic()
    with pytest.raises(Exception):
        SmtpMailer(SmtpConfig("127.0.0.1", srv.getsockname()[1], "gw@example.com", "none")).send("a@example.com", "s", "t")
    assert time.monotonic() - t0 < 3
    srv.close()
