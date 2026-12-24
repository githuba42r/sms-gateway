"""Rate limiting: a small Protocol plus an in-process sliding-window implementation."""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable, Protocol

from flask import abort, jsonify, make_response


class RateLimiter(Protocol):
    def allow(self, key: str, limit: int, window_s: int) -> bool: ...


class InProcessRateLimiter:
    """Sliding window log per key. Thread-safe; memory bounded by ``max_keys`` (expired keys are
    reclaimed first, then the least recently active key is dropped)."""

    def __init__(self, clock: Callable[[], float] = time.time, max_keys: int = 10_000):
        self._clock, self._max = clock, max_keys
        self._hits: dict[str, deque] = {}
        self._windows: dict[str, int] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int) -> bool:
        now = self._clock()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                self._make_room(now)
                q = self._hits[key] = deque()
            self._windows[key] = window_s
            while q and q[0] <= now - window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def retry_after(self, key: str, window_s: int) -> int:
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return 1
            return max(1, math.ceil(q[0] + window_s - self._clock()))

    def _make_room(self, now: float) -> None:
        if len(self._hits) < self._max:
            return
        for k in [k for k, q in self._hits.items()
                  if not q or q[-1] <= now - self._windows.get(k, 0)]:
            del self._hits[k], self._windows[k]
        while len(self._hits) >= self._max:     # still full: drop the stalest key
            k = min(self._hits, key=lambda x: self._hits[x][-1] if self._hits[x] else 0)
            del self._hits[k], self._windows[k]


def rate_limit(services, key: str, limit: int, window_s: int) -> None:
    """Aborts with 429 {error: rate_limited} + Retry-After when ``key`` is over its limit."""
    lim = services.limiter
    if lim.allow(key, limit, window_s):
        return
    ra = getattr(lim, "retry_after", None)
    secs = ra(key, window_s) if ra else window_s
    resp = make_response(jsonify(error="rate_limited"), 429)
    resp.headers["Retry-After"] = str(secs)
    abort(resp)
