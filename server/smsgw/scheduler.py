"""Background maintenance: doorbell retries, expiry, probe/offline sweeps, webhook delivery.

Only one scheduler acts at a time across processes: a lease row in the settings table
(``holder|expiry``) is taken with compare-and-set, TTL 45 s, renewed on every tick.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Callable, Optional

log = logging.getLogger(__name__)

LEASE_KEY = "scheduler_lease"
LEASE_TTL_S = 45
TICK_S = 15
PRUNE_EVERY_S = 3600


class Scheduler:
    def __init__(self, jobs, devices, webhooks, settings_repo, clock: Callable[[], float] = time.time,
                 *, holder: Optional[str] = None):
        self._jobs, self._devices, self._hooks = jobs, devices, webhooks
        self._settings, self._clock = settings_repo, clock
        self.holder = holder or uuid.uuid4().hex
        self._last_prune: Optional[float] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ---- lease ----
    def _acquire(self, now: float) -> bool:
        new = f"{self.holder}|{int(now) + LEASE_TTL_S}"
        cur = self._settings.get(LEASE_KEY)
        if cur is not None:
            holder, _, exp = cur.partition("|")
            try:
                valid = int(exp) > now
            except ValueError:
                valid = False
            if holder != self.holder and valid:
                return False
        return self._settings.compare_and_set(LEASE_KEY, cur, new)

    # ---- work ----
    def _step(self, name: str, fn) -> None:
        try:
            fn()
        except Exception as e:  # noqa: BLE001  (type only: messages may carry user data)
            log.error("scheduler: step %s failed: %s", name, e.__class__.__name__)

    def tick(self, now: Optional[float] = None) -> bool:
        """Runs one maintenance pass; returns False if another scheduler holds the lease."""
        now = self._clock() if now is None else now
        try:
            if not self._acquire(now):
                return False
        except Exception as e:  # noqa: BLE001
            log.error("scheduler: lease failed: %s", e.__class__.__name__)
            return False
        t = int(now)
        self._step("doorbell", lambda: self._doorbells(t))
        self._step("expire", lambda: self._jobs.expire_sweep(t))
        self._step("probes", lambda: self._devices.sweep_probes(now))
        self._step("offline", lambda: self._devices.sweep_offline(now))
        self._step("webhooks", lambda: self._hooks.deliver_due(now))
        if self._last_prune is None or now - self._last_prune >= PRUNE_EVERY_S:
            self._last_prune = now
            self._step("prune", lambda: self._hooks.prune_deliveries(now))
        return True

    def _doorbells(self, t: int) -> None:
        for job in self._jobs.due_for_doorbell(t):
            self._step("doorbell_retry", lambda j=job: self._jobs.retry_doorbell(j.id, t))

    # ---- thread ----
    def start(self, interval_s: float = TICK_S) -> None:
        if self._thread is not None:
            return

        def run():
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(interval_s)

        self._thread = threading.Thread(target=run, name="smsgw-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
