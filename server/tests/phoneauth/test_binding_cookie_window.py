"""Review M2 (final-review-phoneauth.md, Task 74a): the web binding cookie must outlive the TOTP step, which can end up to
start + 120 s (approval) + 60 s (complete) + 300 s (code window) after start."""
import pytest

from smsgw import totp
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


def test_slow_correct_totp_code_after_the_start_cookie_window(w):
    secret, _ = w.enable_totp()
    jar = FakeClockJar(w)
    r = jar.post("/api/v1/auth/phone/start", {"identifier": EMAIL, "client": "web"})
    rid, h = r.json["request_id"], {"X-Login-Secret": r.json["poll_secret"]}
    w.clock.t += REQUEST_TTL_S - 10                                   # the phone approves late
    ring = w.phone.last_auth()
    assert w.phone.decide(ring, uv=False).json == {"status": "approved"}
    w.clock.t += APPROVED_WINDOW_S - 5                                # the browser asks for the code step late
    r = jar.post(f"/api/v1/auth/phone/{rid}/complete", {}, h)
    assert r.status_code == 200 and r.json["totp_required"] is True
    w.clock.t += CODE_WINDOW_S - 10                                   # a slow but correct code, ~ start + 405 s
    r = jar.post(f"/api/v1/auth/phone/{rid}/complete", {"code": totp.code_at(secret, w.clock.t)}, h)
    assert r.status_code == 200, r.json
    assert r.json["account"]["username"] == "alice"


def test_totp_answer_reissues_the_binding_cookie_for_the_code_window(w):
    w.enable_totp()
    b = w.browser()
    b.start(EMAIL)
    w.phone.decide(uv=False)
    r = b.complete()
    assert r.json["totp_required"] is True
    sc = r.headers.get("Set-Cookie") or ""
    assert "smsgw_plogin=" in sc and f"Max-Age={CODE_WINDOW_S}" in sc and "HttpOnly" in sc and "SameSite=Strict" in sc
