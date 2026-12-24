import pytest

from smsgw.config import load_settings

BASE = {"PUBLIC_URL": "https://sms.example.com", "MASTER_KEY_FILE": "/k/m", "SERVER_KEY_FILE": "/k/s"}


def test_defaults():
    s = load_settings(BASE)
    assert (s.waitress_threads, s.sse_max_streams, s.sse_max_streams_per_account) == (32, 16, 6)


def test_env_overrides():
    s = load_settings({**BASE, "WAITRESS_THREADS": "64", "SSE_MAX_STREAMS": "40", "SSE_MAX_STREAMS_PER_ACCOUNT": "3"})
    assert (s.waitress_threads, s.sse_max_streams, s.sse_max_streams_per_account) == (64, 40, 3)


def test_streams_disabled_is_allowed():
    assert load_settings({**BASE, "SSE_MAX_STREAMS": "0", "WAITRESS_THREADS": "8"}).sse_max_streams == 0


@pytest.mark.parametrize("env", [{"SSE_MAX_STREAMS": "30"},                       # 32 threads < 30 + 8
                                 {"WAITRESS_THREADS": "10"},
                                 {"SSE_MAX_STREAMS_PER_ACCOUNT": "0"},
                                 {"SSE_MAX_STREAMS": "-1"}])
def test_unsafe_thread_budget_is_refused(env):
    with pytest.raises(ValueError):
        load_settings({**BASE, **env})
