"""Rate limiting: a small Protocol plus an in-process sliding-window implementation."""
from __future__ import annotations

import ipaddress
import math
import threading
import time
from collections import OrderedDict, deque
from typing import Callable, Protocol

from flask import abort, jsonify, make_response, request


class RateLimiter(Protocol):
    def allow(self, key: str, limit: int, window_s: int) -> bool: ...


class InProcessRateLimiter:
    """Sliding window log per key. Thread-safe; memory bounded by ``max_keys`` (LRU eviction)."""

    def __init__(self, clock: Callable[[], float] = time.time, max_keys: int = 10_000):
        self._clock, self._max = clock, max_keys
        self._hits: "OrderedDict[str, deque]" = OrderedDict()   # LRU order: oldest first
        self._windows: dict[str, int] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int) -> bool:
        now = self._clock()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                while len(self._hits) >= self._max:      # O(1) LRU eviction
                    old, _ = self._hits.popitem(last=False)
                    self._windows.pop(old, None)
                q = self._hits[key] = deque()
            else:
                self._hits.move_to_end(key)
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

def client_key() -> str:
    """Limiter identity of the caller: IPv4 address, or the /64 for IPv6 (one host owns a /64)."""
    addr = request.remote_addr or "?"
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return addr
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return addr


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
