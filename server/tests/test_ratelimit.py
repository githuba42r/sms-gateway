import json

import pytest

from smsgw.ratelimit import InProcessRateLimiter

from e2e_helpers import DeviceClient, make_app, user_session
from jobs.conftest import Clock


def test_sliding_window():
    t = Clock(100.0)
    rl = InProcessRateLimiter(clock=t)
    assert all(rl.allow("k", 3, 60) for _ in range(3))
    assert rl.allow("k", 3, 60) is False
    assert rl.allow("other", 3, 60) is True
    t.t += 59
    assert rl.allow("k", 3, 60) is False
    t.t += 2
    assert rl.allow("k", 3, 60) is True


def test_bounded_memory_evicts():
    t = Clock(0.0)
    rl = InProcessRateLimiter(clock=t, max_keys=50)
    for i in range(500):
        t.t += 0.001
        rl.allow(f"k{i}", 5, 60)
    assert len(rl._hits) <= 50
    t.t += 1000     # expired keys are reclaimed
    rl.allow("x", 5, 60)
    assert len(rl._hits) <= 50


def test_thread_safety():
    import threading
    rl = InProcessRateLimiter(clock=lambda: 1.0)
    ok = []
    def w():
        for _ in range(50):
            ok.append(rl.allow("k", 100, 60))
    ts = [threading.Thread(target=w) for _ in range(8)]
    [x.start() for x in ts]; [x.join() for x in ts]
    assert sum(ok) == 100


def _limited(r):
    assert r.status_code == 429, r.status_code
    assert r.json == {"error": "rate_limited"}
    assert int(r.headers["Retry-After"]) >= 1


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    app, fcm, hook = make_app(tmp_path, clock, settings={"send_rate_per_min": 3})
    # login/signup are refused until an administrator exists (/setup first): give the server one
    app.extensions["smsgw"].repos.accounts.create("sysadmin", role="admin", status="active", now=1)
    return app, app.test_client(), clock


def test_login_per_ip(env):
    app, c, clock = env
    for _ in range(20):
        assert c.post("/api/v1/auth/login", json={"username": "a", "password": "b"}).status_code == 401
    _limited(c.post("/api/v1/auth/login", json={"username": "a", "password": "b"}))
    clock.t += 61
    assert c.post("/api/v1/auth/login", json={"username": "a", "password": "b"}).status_code == 401


def test_signup_per_ip(env):
    app, c, clock = env
    for i in range(5):
        assert c.post("/api/v1/auth/signup", json={"username": f"user{i}", "email": f"user{i}@example.com", "password": "long enough pw"}).status_code == 201
    _limited(c.post("/api/v1/auth/signup", json={"username": "user9", "email": "user9@example.com", "password": "long enough pw"}))


def test_register_per_ip_and_per_token(env):
    app, c, clock = env
    for _ in range(10):
        assert c.post("/api/v1/device/register", json={"token": "same"}).status_code == 400
    _limited(c.post("/api/v1/device/register", json={"token": "same"}))
    # other IP, same proof: per-token limit (10 / 15 min) still applies
    c2 = app.test_client()
    r = c2.post("/api/v1/device/register", json={"token": "same"}, environ_base={"REMOTE_ADDR": "10.9.9.9"})
    _limited(r)
    r = c2.post("/api/v1/device/register", json={"token": "fresh"}, environ_base={"REMOTE_ADDR": "10.9.9.9"})
    assert r.status_code == 400


def test_pair_per_account(env):
    app, c, clock = env
    csrf = user_session(c)
    for _ in range(10):
        assert c.post("/api/v1/devices/pair", headers=csrf).status_code == 200
    _limited(c.post("/api/v1/devices/pair", headers=csrf))


def test_send_per_account_configurable(env):
    app, c, clock = env
    csrf = user_session(c)
    for _ in range(3):   # no device -> 409, but still counted
        assert c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "x"}).status_code == 409
    _limited(c.post("/api/v1/messages", headers=csrf, json={"to": "+61412345678", "text": "x"}))


def test_trust_proxy(tmp_path):
    clock = Clock()
    app, *_ = make_app(tmp_path, clock, settings={"trust_proxy": True})
    app.extensions["smsgw"].repos.accounts.create("sysadmin", role="admin", status="active", now=1)
    c = app.test_client()
    for _ in range(20):
        c.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "1.2.3.4"})
    _limited(c.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "1.2.3.4"}))
    assert c.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "5.6.7.8"}).status_code == 401
    # without trust_proxy the header is ignored
    other = tmp_path / "b"
    other.mkdir()
    app2, *_ = make_app(other, clock)
    app2.extensions["smsgw"].repos.accounts.create("sysadmin", role="admin", status="active", now=1)
    c2 = app2.test_client()
    for i in range(20):
        c2.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": f"9.9.9.{i}"})
    _limited(c2.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "7.7.7.7"}))


def test_lru_eviction_keeps_recent_keys():
    t = Clock(0.0)
    rl = InProcessRateLimiter(clock=t, max_keys=3)
    for k in ("a", "b", "c"):
        rl.allow(k, 1, 60)
    rl.allow("a", 1, 60)           # touch a -> b is least recently used
    rl.allow("d", 1, 60)
    assert list(rl._hits) == ["c", "a", "d"]


def test_ipv6_bucketed_by_slash64(env):
    app, c, clock = env
    for i in range(20):
        c.post("/api/v1/auth/login", json={}, environ_base={"REMOTE_ADDR": f"2001:db8:1:2::{i + 1:x}"})
    _limited(c.post("/api/v1/auth/login", json={}, environ_base={"REMOTE_ADDR": "2001:db8:1:2:ffff::9"}))
    assert c.post("/api/v1/auth/login", json={}, environ_base={"REMOTE_ADDR": "2001:db8:1:3::1"}).status_code == 401
