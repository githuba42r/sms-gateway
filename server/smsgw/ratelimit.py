"""Rate limiting: a small Protocol plus an in-process sliding-window implementation."""
from __future__ import annotations

import ipaddress
import math
import threading
import time
from collections import OrderedDict, deque
from typing import Callable, Optional, Protocol

from flask import abort, jsonify, make_response, request


class RateLimiter(Protocol):
    def allow(self, key: str, limit: int, window_s: int) -> bool: ...   # InProcessRateLimiter also takes cost=


# Task 71 (L6): one holder of a /48 has 65,536 /64s. Each /64 is its own key (client_key), but at most
# KEYS_PER_V6_GROUP keys per (namespace, /48) are kept; further /64s of that /48 share ONE overflow key, so churning
# /64s can neither grow the table nor evict other callers' buckets. Before an LRU eviction, keys whose window has
# passed are dropped first.
KEYS_PER_V6_GROUP = 64


def _v6_group(key: str) -> Optional[str]:
    """``<namespace>:<the /48>`` for a key that ends in an IPv6 /64 (``login:ip:2001:db8:1:2::/64``), else None."""
    if not key.endswith("/64"):
        return None
    for i, ch in enumerate(key):
        if ch != ":":
            continue
        try:
            net = ipaddress.ip_network(key[i + 1:], strict=False)
        except ValueError:
            continue
        if net.version == 6 and net.prefixlen == 64:
            return key[:i + 1] + str(net.supernet(new_prefix=48))
        return None
    return None


class InProcessRateLimiter:
    """Sliding window log per key. Thread-safe; memory bounded by ``max_keys`` (LRU eviction, expired keys first)
    and by KEYS_PER_V6_GROUP per IPv6 /48 (see above); a key's log never holds more than its limit."""

    def __init__(self, clock: Callable[[], float] = time.time, max_keys: int = 10_000,
                 keys_per_v6_group: int = KEYS_PER_V6_GROUP):
        self._clock, self._max, self._per_group = clock, max_keys, keys_per_v6_group
        self._hits: "OrderedDict[str, deque]" = OrderedDict()   # LRU order: oldest first
        self._windows: dict[str, int] = {}
        self._groups: dict[str, int] = {}                       # v6 group -> keys it holds
        self._lock = threading.Lock()

    def _drop(self, key: str) -> None:
        self._hits.pop(key, None)
        self._windows.pop(key, None)
        g = _v6_group(key)
        if g is not None and g in self._groups:
            self._groups[g] -= 1
            if self._groups[g] <= 0:
                del self._groups[g]

    def _make_room(self, now: float) -> None:
        stale = []
        for k, q in self._hits.items():               # the least recently used end only: bounded work per insert
            if len(stale) >= 256 or (q and q[-1] > now - self._windows.get(k, 0)):
                break
            stale.append(k)
        for k in stale:
            self._drop(k)
        while len(self._hits) >= self._max:      # O(1) LRU eviction
            self._drop(next(iter(self._hits)))

    def resolve(self, key: str) -> str:
        """The key a call is counted under (the overflow key of a full IPv6 /48 group, else ``key``)."""
        with self._lock:
            return self._resolve(key)

    def _resolve(self, key: str) -> str:
        if key in self._hits:
            return key
        g = _v6_group(key)
        if g is not None and self._groups.get(g, 0) >= self._per_group:
            return g + "*"
        return key

    def allow(self, key: str, limit: int, window_s: int, cost: int = 1) -> bool:
        """``cost`` hits are taken together, or none (Task 71, L7: one send request counts each recipient)."""
        now = self._clock()
        with self._lock:
            key = self._resolve(key)
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= self._max:
                    self._make_room(now)
                q = self._hits[key] = deque()
                g = _v6_group(key)
                if g is not None:
                    self._groups[g] = self._groups.get(g, 0) + 1
            else:
                self._hits.move_to_end(key)
            self._windows[key] = window_s
            while q and q[0] <= now - window_s:
                q.popleft()
            if len(q) + cost > limit:
                return False
            q.extend([now] * cost)
            return True

    def retry_after(self, key: str, window_s: int) -> int:
        with self._lock:
            q = self._hits.get(self._resolve(key))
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


def rate_limit(services, key: str, limit: int, window_s: int, cost: int = 1) -> None:
    """Aborts with 429 {error: rate_limited} + Retry-After when ``key`` is over its limit. ``cost`` > 1 takes that many
    hits at once (all or none)."""
    lim = services.limiter
    if (lim.allow(key, limit, window_s) if cost == 1 else lim.allow(key, limit, window_s, cost=cost)):
        return
    ra = getattr(lim, "retry_after", None)
    secs = ra(key, window_s) if ra else window_s
    resp = make_response(jsonify(error="rate_limited"), 429)
    resp.headers["Retry-After"] = str(secs)
    abort(resp)
