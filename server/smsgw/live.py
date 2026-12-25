"""Live updates for the web app (Task 48): an in-process, per-account publish/subscribe hub behind ``GET /api/v1/events``
(Server-Sent Events).

* Publishers (pairing, device, contacts, message services and the job repository wrapper below) call ``publish`` AFTER
  their write committed. ``publish`` never raises into the caller and never blocks on a slow reader.
* Events carry identifiers and states only (no message bodies, numbers, contact data, codes or credentials); a client
  re-fetches through the normal API. ``device.updated`` is the one exception by design: its payload is the same view
  ``GET /api/v1/devices`` returns for that device (it is computed only when somebody is listening).
* Ids are ``<epoch>-<n>``: ``n`` is monotonic within this process, ``epoch`` is random per process, so a client that
  reconnects to a restarted server (or another worker process) gets ``resync`` instead of a silent gap.
* A small ring buffer per account (``ring_size`` events) serves ``Last-Event-ID`` resumes. Whenever an event could not
  be kept (evicted from the ring, or skipped because nobody of that account was listening) a "floor" moves up; a resume
  from below the floor gets ``resync`` (the client then reloads what it shows).
* In-process only: with several worker processes a stream only sees events of its own process. The web app keeps a slow
  safety poll (60 s while the stream is healthy, 15 s while it is down) for that case and for proxies that cut streams.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Union

log = logging.getLogger(__name__)

RING_SIZE = 200
QUEUE_MAX = 256            # per stream; a reader this far behind gets `resync` instead of the backlog
MAX_MESSAGE_IDS = 50       # ids listed in one message.new event (the count is always exact)
# The only event types an extension-token stream ever receives (spec 2026-12-26-extension-oauth-design.md §8.2): the filter is
# applied by the Subscriber itself, at replay (subscribe) and at dispatch (publish), so nothing else can reach such a stream.
EXTENSION_EVENTS = frozenset({"contacts.synced", "contacts.changed"})


class TooManyStreams(Exception):
    def __init__(self, scope: str):
        super().__init__(scope)
        self.scope = scope     # "account" | "server"


@dataclass
class _Event:
    seq: int
    event: str
    data: str              # JSON text
    device_id: Optional[str]


@dataclass(eq=False)
class Subscriber:
    account_id: str
    restrict_device: Optional[str]
    cond: threading.Condition = field(default_factory=threading.Condition)
    queue: deque = field(default_factory=deque)
    resync: bool = False
    closed: bool = False
    ip: Optional[str] = None
    only_events: Optional[frozenset] = None     # None = every event type; else only these (extension tokens)

    def allows(self, ev: _Event) -> bool:
        if self.only_events is not None and ev.event not in self.only_events:
            return False
        return self.restrict_device is None or (ev.device_id is not None and ev.device_id == self.restrict_device)

    def _push(self, ev: _Event, queue_max: int) -> None:
        with self.cond:
            if len(self.queue) >= queue_max:
                self.queue.clear()
                self.resync = True
            else:
                self.queue.append(ev)
            self.cond.notify_all()

    def wait(self, timeout: float) -> tuple[list[_Event], bool]:
        """Waits up to ``timeout`` s for events; returns (events, resync_needed) and clears both."""
        with self.cond:
            if not self.queue and not self.resync and not self.closed:
                self.cond.wait(timeout)
            items, rs = list(self.queue), self.resync
            self.queue.clear()
            self.resync = False
            return items, rs

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify_all()


Payload = Union[dict, Callable[[], Optional[dict]]]


class LiveHub:
    def __init__(self, *, max_streams: int = 16, per_account: int = 6, ring_size: int = RING_SIZE,
                 queue_max: int = QUEUE_MAX, keepalive_s: float = 10.0, tick_s: float = 1.0,
                 recheck_s: float = 15.0, max_age_s: float = 1800.0, per_ip: int = 8, reserved: int = 4):
        self.max_streams, self.per_account = max_streams, per_account
        # Task 71 (L9): at most per_ip streams per client address (IPv6: its /64), and the last ``reserved`` slots (never
        # more than a quarter of max_streams) only for an account that has no stream yet, so a few busy accounts
        # cannot push every other user to polling
        self.per_ip, self.reserved = per_ip, reserved
        self.ring_size, self.queue_max = ring_size, queue_max
        self.keepalive_s, self.tick_s, self.recheck_s = keepalive_s, tick_s, recheck_s
        self.max_age_s = max_age_s       # 0 = streams are never ended by the server (Task 50)
        self.epoch = secrets.token_hex(4)
        self._lock = threading.Lock()
        self._seq = 0
        self._global_floor = 0
        self._rings: dict[str, deque] = {}
        self._floor: dict[str, int] = {}
        self._subs: dict[str, set[Subscriber]] = {}
        self._total = 0
        self._by_ip: dict[str, int] = {}
        self._pairings: dict[str, tuple[str, int]] = {}     # pairing_id -> (account_id, expires_ts)

    # ---- ids ----
    def event_id(self, seq: int) -> str:
        return f"{self.epoch}-{seq}"

    def current_id(self) -> str:
        with self._lock:
            return self.event_id(self._seq)

    def _parse_id(self, raw: Optional[str]) -> Optional[int]:
        """The sequence number of a Last-Event-ID of THIS process, -1 when it belongs elsewhere, None when absent."""
        if not raw:
            return None
        epoch, _, n = raw.strip().partition("-")
        if epoch != self.epoch or not n.isdigit():
            return -1
        return int(n)

    # ---- state ----
    def stream_count(self, account_id: Optional[str] = None) -> int:
        with self._lock:
            return self._total if account_id is None else len(self._subs.get(account_id, ()))

    def has_subscribers(self, account_id: Optional[str] = None) -> bool:
        return self.stream_count(account_id) > 0

    # ---- publish ----
    def publish(self, account_id: Optional[str], event: str, payload: Payload,
                device_id: Optional[str] = None) -> None:
        """Delivers ``event`` to the account's streams. ``payload`` may be a callable, evaluated only when the account
        has a listener. Never raises."""
        try:
            self._publish(account_id, event, payload, device_id)
        except Exception as e:  # noqa: BLE001  (a live update must never break the write that caused it)
            log.error("live: publish %s failed: %s", event, e.__class__.__name__)

    def _publish(self, account_id, event, payload, device_id) -> None:
        if not account_id:
            return
        with self._lock:
            listening = bool(self._subs.get(account_id))
            if not listening:
                self._seq += 1
                self._floor[account_id] = self._seq     # a later resume from before this point must resync
                return
        data = payload() if callable(payload) else payload
        if data is None:
            return
        text = json.dumps(data, separators=(",", ":"), sort_keys=True)
        with self._lock:
            self._seq += 1
            ev = _Event(self._seq, event, text, device_id)
            ring = self._rings.setdefault(account_id, deque())
            ring.append(ev)
            while len(ring) > self.ring_size:
                self._floor[account_id] = ring.popleft().seq
            targets = [s for s in self._subs.get(account_id, ()) if s.allows(ev)]
        for s in targets:
            s._push(ev, self.queue_max)

    def missed(self) -> None:
        """Something changed for an unknown account while nobody listened at all: every resume from before now resyncs."""
        with self._lock:
            self._seq += 1
            self._global_floor = self._seq

    # ---- subscribe ----
    def subscribe(self, account_id: str, restrict_device: Optional[str] = None,
                  last_event_id: Optional[str] = None, ip: Optional[str] = None,
                  only_events: Optional[frozenset] = None) -> tuple[Subscriber, list[_Event], bool]:
        """Registers a stream. Returns (subscriber, replay events, resync_needed). Raises TooManyStreams
        (scope ``server`` | ``account`` | ``ip``). ``only_events``: the stream receives only these event types (replay and
        live), e.g. EXTENSION_EVENTS; it counts against the same caps as any stream."""
        sub = Subscriber(account_id, restrict_device, ip=ip, only_events=only_events)
        last = self._parse_id(last_event_id)
        with self._lock:
            if self._total >= self.max_streams:
                raise TooManyStreams("server")
            held = len(self._subs.get(account_id, ()))
            if held >= self.per_account:
                raise TooManyStreams("account")
            if ip is not None and self._by_ip.get(ip, 0) >= self.per_ip:
                raise TooManyStreams("ip")
            if held and self._total >= self.max_streams - min(self.reserved, self.max_streams // 4):
                raise TooManyStreams("server")              # the reserved slots: for accounts without a stream
            replay, resync = [], False
            if last is not None:
                floor = max(self._floor.get(account_id, 0), self._global_floor)
                if last < 0 or last > self._seq or last < floor:
                    resync = True
                else:
                    replay = [e for e in self._rings.get(account_id, ()) if e.seq > last and sub.allows(e)]
            self._subs.setdefault(account_id, set()).add(sub)
            self._total += 1
            if ip is not None:
                self._by_ip[ip] = self._by_ip.get(ip, 0) + 1
        return sub, replay, resync

    def unsubscribe(self, sub: Subscriber) -> None:
        with self._lock:
            subs = self._subs.get(sub.account_id)
            if subs is not None and sub in subs:
                subs.discard(sub)
                self._total -= 1
                if sub.ip is not None and sub.ip in self._by_ip:
                    self._by_ip[sub.ip] -= 1
                    if self._by_ip[sub.ip] <= 0:
                        del self._by_ip[sub.ip]
                if not subs:
                    del self._subs[sub.account_id]
        sub.close()

    def close_all(self) -> None:
        with self._lock:
            subs = [s for group in self._subs.values() for s in group]
        for s in subs:
            s.close()

    # ---- pairing codes (pairing.expired) ----
    def track_pairing(self, pairing_id: str, account_id: str, expires_ts: int) -> None:
        with self._lock:
            self._pairings[pairing_id] = (account_id, int(expires_ts))

    def pairing_done(self, pairing_id: str) -> None:
        with self._lock:
            self._pairings.pop(pairing_id, None)

    def sweep(self, now: float) -> None:
        """Publishes ``pairing.expired`` for codes of this process whose time ran out unused. Called by every stream about
        once a second (cheap: a dict scan)."""
        with self._lock:
            if not self._pairings:
                return
            due = [(pid, a) for pid, (a, exp) in self._pairings.items() if exp <= now]
            for pid, _ in due:
                del self._pairings[pid]
        for pid, acct in due:
            self.publish(acct, "pairing.expired", {"pairing_id": pid})


def frame(event: Optional[str], data: Optional[str], event_id: Optional[str] = None) -> str:
    """One SSE frame. ``data`` is JSON text (never contains a newline)."""
    out = []
    if event_id is not None:
        out.append(f"id: {event_id}")
    if event is not None:
        out.append(f"event: {event}")
    out.append(f"data: {data if data is not None else '{}'}")
    return "\n".join(out) + "\n\n"


class LiveJobRepo:
    """Wraps the job repository: every successful state change (create, lease, set_state) publishes ``job.updated``
    {job_id, device_id, state} after the repository call returned (each call is its own committed transaction).
    Everything else passes straight through."""

    def __init__(self, inner, hub: LiveHub):
        self._inner, self._hub = inner, hub

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _emit(self, job) -> None:
        if job is not None:
            self._hub.publish(job.account_id, "job.updated",
                              {"job_id": job.id, "device_id": job.device_id, "state": job.state}, job.device_id)

    def create(self, job):
        j = self._inner.create(job)
        self._emit(j)
        return j

    def create_if_device_active(self, job):
        ok = self._inner.create_if_device_active(job)
        if ok:
            self._emit(job)
        return ok

    def create_all_if_device_active(self, jobs):
        ok = self._inner.create_all_if_device_active(jobs)
        if ok:
            for job in jobs:
                self._emit(job)
        return ok

    def announce(self, job_ids) -> None:
        """job.updated for jobs another repository changed in its own transaction (a device status transition)."""
        for jid in job_ids or ():
            try:
                if self._hub.has_subscribers():
                    self._emit(self._inner.get(jid))
                else:
                    self._hub.missed()
            except Exception as e:  # noqa: BLE001
                log.error("live: job.updated failed: %s", e.__class__.__name__)

    def lease_next(self, *a, **kw):
        j = self._inner.lease_next(*a, **kw)
        self._emit(j)
        return j

    def set_state(self, job_id, *a, **kw):
        ok = self._inner.set_state(job_id, *a, **kw)
        if ok:
            try:
                if self._hub.has_subscribers():
                    self._emit(self._inner.get(job_id))
                else:
                    self._hub.missed()
            except Exception as e:  # noqa: BLE001
                log.error("live: job.updated failed: %s", e.__class__.__name__)
        return ok


class LiveSink:
    """Event-sink adapter (see events.CompositeEventSink): turns producer events without a direct live hook into live
    updates. ``devices`` (a DeviceService) is attached once it exists."""

    def __init__(self, hub: LiveHub):
        self._hub = hub
        self.devices = None

    def on_event(self, event: str, payload: dict) -> None:
        if event == "device.unregistered" and self.devices is not None:
            self.devices.publish_updated(payload.get("device_id"))


def monotonic() -> float:
    return time.monotonic()
