"""Review L2 (final-review-phoneauth.md, Task 74a): the per-request status limiter is keyed only after the request id and
poll secret check out, so attacker-chosen ids cannot flood the shared limiter."""
import pytest

from .conftest import EMAIL, AllowAll, PhoneWorld


@pytest.fixture
def w(tmp_path):
    w = PhoneWorld(tmp_path)
    w.ns.services.limiter = AllowAll()
    return w


# ---------------- L2: attacker-chosen request ids create no limiter keys ----------------

def test_status_limiter_keys_only_for_authenticated_requests(w):
    from smsgw.ratelimit import InProcessRateLimiter
    lim = InProcessRateLimiter(clock=lambda: w.clock.t)
    w.ns.services.limiter = lim
    c = w.app.test_client()
    for i in range(50):
        assert c.get(f"/api/v1/auth/phone/zz{i:030d}/status", headers={"X-Login-Secret": "x"}).status_code == 404
    assert not [k for k in lim._hits if k.startswith("pa:status:req:")]
    b = w.browser()
    b.start(EMAIL)
    assert b.status().status_code == 200
    assert [k for k in lim._hits if k.startswith("pa:status:req:")] == [f"pa:status:req:{b.rid}"]
    for _ in range(59):
        b.status()
    assert b.status().status_code == 429                              # the per-request limit still applies
