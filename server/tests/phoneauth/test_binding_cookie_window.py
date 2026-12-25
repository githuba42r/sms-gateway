"""Review M2 (final-review-phoneauth.md, Task 74a): the web binding cookie must outlive the TOTP step, which can end up to
start + 120 s (approval) + 60 s (complete) + 300 s (code window) after start."""
import pytest

from smsgw import totp
from smsgw.api.v1_phoneauth import CODE_COOKIE_TTL_S, COOKIE_TTL_S, binding_cookie_name
from smsgw.phoneauth import APPROVED_WINDOW_S, CODE_WINDOW_S, REQUEST_TTL_S

from .conftest import EMAIL, AllowAll, PhoneWorld


@pytest.fixture
def w(tmp_path):
    w = PhoneWorld(tmp_path)
    w.ns.services.limiter = AllowAll()
    return w


# ---------------- M2: the binding cookie lives through the TOTP step ----------------

class FakeClockJar:
    """A cookie jar that honours Max-Age against the world's fake clock (the test client's own jar uses wall time)."""

    def __init__(self, w):
        self.w, self.c, self.jar = w, w.app.test_client(use_cookies=False), {}

    def _take(self, r):
        for sc in r.headers.getlist("Set-Cookie"):
            name, _, rest = sc.partition("=")
            value, *attrs = rest.split(";")
            age = next((int(a.split("=")[1]) for a in attrs if a.strip().lower().startswith("max-age=")), None)
            if age is not None and age <= 0:
                self.jar.pop(name, None)
            else:
                self.jar[name] = (value, self.w.clock.t + age if age is not None else None)
        return r

    def _hdr(self, h):
        live = {k: v for k, (v, exp) in self.jar.items() if exp is None or self.w.clock.t < exp}
        return {**h, "Cookie": "; ".join(f"{k}={v}" for k, v in live.items())} if live else h

    def post(self, path, json, headers=None):
        return self._take(self.c.post(path, json=json, headers=self._hdr(headers or {})))

    def get(self, path, headers=None):
        return self._take(self.c.get(path, headers=self._hdr(headers or {})))


def _plogin(r):
    """The binding cookie's Set-Cookie header ('' when the response does not set it; the session cookie is ignored)."""
    return next((sc for sc in r.headers.getlist("Set-Cookie") if "smsgw_plogin=" in sc.split(";")[0]), "")


def _to_code_step(w, jar):
    """start; the phone approves late; the browser asks for the code step late. Returns (rid, headers, secret)."""
    secret, _ = w.enable_totp()
    r = jar.post("/api/v1/auth/phone/start", {"identifier": EMAIL, "client": "web"})
    rid, h = r.json["request_id"], {"X-Login-Secret": r.json["poll_secret"]}
    w.clock.t += REQUEST_TTL_S - 10
    assert w.phone.decide(w.phone.last_auth(), uv=False).json == {"status": "approved"}
    w.clock.t += APPROVED_WINDOW_S - 5
    r = jar.post(f"/api/v1/auth/phone/{rid}/complete", {}, h)
    assert r.status_code == 200 and r.json["totp_required"] is True
    return rid, h, secret


def test_slow_correct_totp_code_after_the_start_cookie_window(w):
    """The code is judged when it arrives (inside the code window), not by how long ago the account was identified."""
    jar = FakeClockJar(w)
    rid, h, secret = _to_code_step(w, jar)
    w.clock.t += CODE_WINDOW_S - 10                                   # a slow but correct code, ~ start + 405 s
    r = jar.post(f"/api/v1/auth/phone/{rid}/complete", {"code": totp.code_at(secret, w.clock.t)}, h)
    assert r.status_code == 200, r.json
    assert r.json["account"]["username"] == "alice"


def test_correct_code_after_the_code_window_is_expired_not_a_binding_error(w):
    jar = FakeClockJar(w)
    rid, h, secret = _to_code_step(w, jar)
    w.clock.t += CODE_WINDOW_S + 1
    r = jar.post(f"/api/v1/auth/phone/{rid}/complete", {"code": totp.code_at(secret, w.clock.t)}, h)
    assert r.status_code == 410 and r.json == {"error": "expired"}


def test_status_poll_refreshes_only_a_matching_cookie(w):
    jar = FakeClockJar(w)
    r = jar.post("/api/v1/auth/phone/start", {"identifier": EMAIL, "client": "web"})
    rid, h = r.json["request_id"], {"X-Login-Secret": r.json["poll_secret"]}
    w.clock.t += 100
    r = jar.get(f"/api/v1/auth/phone/{rid}/status", h)
    assert r.json["status"] == "pending" and f"Max-Age={COOKIE_TTL_S}" in _plogin(r)
    assert w.phone.decide(w.phone.last_auth()).json == {"status": "approved"}
    w.clock.t += APPROVED_WINDOW_S - 1
    r = jar.get(f"/api/v1/auth/phone/{rid}/status", h)                # approved: refreshed again
    assert r.json["status"] == "approved" and f"Max-Age={COOKIE_TTL_S}" in _plogin(r)
    assert jar.post(f"/api/v1/auth/phone/{rid}/complete", {}, h).status_code == 200
    assert not _plogin(jar.get(f"/api/v1/auth/phone/{rid}/status", h))   # terminal: not refreshed
    # a poll without the cookie, or with another request's cookie, gets no Set-Cookie
    b = w.browser()
    b.start(EMAIL)
    other = w.app.test_client(use_cookies=False)
    assert not _plogin(other.get(f"/api/v1/auth/phone/{b.rid}/status", headers=b.h()))
    wrong = binding_cookie_name(w.ns.services.settings.public_url) + "=" + "x" * 43
    r = other.get(f"/api/v1/auth/phone/{b.rid}/status", headers={**b.h(), "Cookie": wrong})
    assert r.json["status"] == "pending" and not _plogin(r)


def test_totp_answer_reissues_the_binding_cookie_for_the_code_window(w):
    w.enable_totp()
    b = w.browser()
    b.start(EMAIL)
    w.phone.decide(uv=False)
    r = b.complete()
    assert r.json["totp_required"] is True
    sc = _plogin(r)
    assert "smsgw_plogin=" in sc and f"Max-Age={CODE_COOKIE_TTL_S}" in sc and "HttpOnly" in sc and "SameSite=Strict" in sc
